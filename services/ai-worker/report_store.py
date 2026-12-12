# services/ai-worker/report_store.py
"""
ForensicReport persistence layer.

Responsibilities:
1. Serialize ForensicReport dict to JSON and store in MinIO
   Path: reports/{jobId}/{pairId}.json
2. Write report reference to Redis Hash
   Key: job:{jobId}:report:{pairId}  (90-day TTL, like the report itself)
3. Publish completion event to Redis Pub/Sub
   Channel: job:{jobId}:events  (consumed by API gateway WebSocket bridge)

Design decisions:
- MinIO write is the source of truth — S3Error propagates to caller for retry.
- Redis writes are best-effort — RedisError is caught and logged (non-fatal).
  The API gateway falls back to polling MinIO directly if Redis is stale.
  The exception is :func:`mark_pairs_done`: job completion depends on it, so
  its errors propagate and the batch is retried.
- Source code lives in codeguard-reports at extracted/{jobId}/{filename}
  (uploaded by the hash-worker). Reports live in codeguard-reports at
  reports/{jobId}/{pairId}.json.
"""

from __future__ import annotations

import json
import logging
import os
import time
from io import BytesIO
from typing import Any

import redis as redis_lib
from minio import Minio
from minio.error import S3Error

logger = logging.getLogger("codeguard.report-store")

# ── Singletons (lazy-initialized) ────────────────────────────────────────────────────────────────────
_minio: Minio | None = None
_redis: redis_lib.Redis | None = None

# Bucket for forensic reports (separate from submissions bucket)
BUCKET_REPORTS    = os.environ.get("MINIO_BUCKET_REPORTS", "codeguard-reports")
BUCKET_SUBMISSIONS = os.environ.get("MINIO_BUCKET_SUBMISSIONS", "codeguard-submissions")

# A job's Redis records live as long as its reports in MinIO (reports/ expire
# after 90 days, infra/minio/init-buckets.sh), so a job page never disappears
# while its reports still exist. Same in hash-worker state.py / api-gateway.
REPORT_TTL = 86_400 * 90
JOB_STATUS_TTL = 86_400 * 90

# Progress at which AI analysis starts (mirrors schemas.AI_PROGRESS_START)
AI_PROGRESS_START = 70

# Atomically: record finished pairs, recompute AI progress, and move the job to
# COMPLETE once every pair has a report. Doing this in one script means two
# workers finishing at the same time can never write progress "backwards"
# over COMPLETE, and redelivered pairs are not double-counted (it is a set).
# Only touches the status while the job is in AI_ANALYSIS.
#   KEYS: [1] job:{id}:status  [2] job:{id}:ai_done
#   ARGV: [1] jobId [2] now [3] ttl [4] progress start [5] events channel [6..] pairIds
_MARK_DONE_LUA = """
for i = 6, #ARGV do
  redis.call('SADD', KEYS[2], ARGV[i])
end
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[3]))
local done = redis.call('SCARD', KEYS[2])
local status = redis.call('HGET', KEYS[1], 'status')
local total = tonumber(redis.call('HGET', KEYS[1], 'pairs_total') or '0') or 0
if status ~= 'AI_ANALYSIS' then
  return {status or '', done, total}
end
local new_status = 'AI_ANALYSIS'
local progress
local message
if total > 0 and done >= total then
  new_status = 'COMPLETE'
  progress = 100
  message = 'Complete: ' .. total .. ' suspicious pairs reported'
else
  local start = tonumber(ARGV[4])
  progress = start + math.floor((99 - start) * done / math.max(total, 1))
  message = 'AI analysis: ' .. done .. '/' .. total .. ' pairs reported'
end
redis.call('HSET', KEYS[1], 'status', new_status, 'progress', tostring(progress),
           'message', message, 'updated_at', ARGV[2], 'pairs_done', tostring(done))
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
redis.call('PUBLISH', ARGV[5], cjson.encode({
  jobId = ARGV[1], status = new_status, progress = progress,
  message = message, timestamp = ARGV[2]
}))
return {new_status, done, total}
"""
_mark_done_script: Any = None

# Fail a job that is still waiting for AI analysis (and only then: a job that
# already reached COMPLETE or FAILED keeps its status). Returns 1 if it failed
# the job, 0 if it left the status alone.
#   KEYS: [1] job:{id}:status
#   ARGV: [1] jobId [2] message [3] now [4] ttl [5] events channel
_FAIL_JOB_LUA = """
local status = redis.call('HGET', KEYS[1], 'status')
if status ~= 'AI_ANALYSIS' then
  return 0
end
redis.call('HSET', KEYS[1], 'status', 'FAILED', 'progress', '0',
           'message', ARGV[2], 'updated_at', ARGV[3])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))
redis.call('PUBLISH', ARGV[5], cjson.encode({
  jobId = ARGV[1], status = 'FAILED', progress = 0,
  message = ARGV[2], timestamp = ARGV[3]
}))
return 1
"""
_fail_job_script: Any = None


def get_minio() -> Minio:
    """Lazy singleton MinIO client."""
    global _minio
    if _minio is None:
        endpoint = os.environ.get("MINIO_ENDPOINT", "localhost")
        port     = os.environ.get("MINIO_PORT", "9000")
        full_ep  = endpoint if ":" in endpoint else f"{endpoint}:{port}"
        _minio = Minio(
            endpoint=full_ep,
            access_key=os.environ.get("MINIO_ACCESS_KEY", "codeguard"),
            secret_key=os.environ.get(
                "MINIO_SECRET_KEY", "codeguard-secret-change-in-prod"
            ),
            secure=os.environ.get("MINIO_USE_SSL", "false").lower() == "true",
        )
    return _minio


def get_redis() -> redis_lib.Redis:
    """Lazy singleton Redis client."""
    global _redis
    if _redis is None:
        _redis = redis_lib.Redis(
            host=os.environ.get("REDIS_HOST", "localhost"),
            port=int(os.environ.get("REDIS_PORT", "6379")),
            decode_responses=True,
        )
    return _redis


def ensure_report_bucket() -> None:
    """Create the codeguard-reports bucket if it doesn't exist (idempotent)."""
    minio = get_minio()
    if not minio.bucket_exists(BUCKET_REPORTS):
        minio.make_bucket(BUCKET_REPORTS)
        logger.info("Created MinIO bucket: %s", BUCKET_REPORTS)


def store_report(
    job_id: str,
    pair_id: str,
    report: dict[str, Any],
) -> str:
    """
    Persist a forensic report to MinIO and index it in Redis.

    Args:
        job_id:  The job this report belongs to.
        pair_id: The suspicious pair this report covers.
        report:  The ForensicReport as a dict (from dataclasses.asdict() or
                 build_synthetic_report()).

    Returns:
        The MinIO object key for the stored report (reports/{jobId}/{pairId}.json).

    Raises:
        S3Error: If MinIO write fails — caller should retry.
        Exception: Any other unexpected error from MinIO.
    """
    object_key = f"reports/{job_id}/{pair_id}.json"

    # ── 1. Serialize with storage metadata ────────────────────────────────────
    report_with_meta = {
        **report,
        "storedAt":  time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "objectKey": object_key,
        "jobId":     job_id,
    }

    json_bytes = json.dumps(report_with_meta, indent=2, ensure_ascii=False).encode("utf-8")
    json_size  = len(json_bytes)

    # ── 2. Upload to MinIO ────────────────────────────────────────────────────
    minio = get_minio()
    minio.put_object(
        bucket_name=BUCKET_REPORTS,
        object_name=object_key,
        data=BytesIO(json_bytes),
        length=json_size,
        content_type="application/json",
        metadata={
            "job-id":  job_id,
            "pair-id": pair_id,
            "verdict": str(report.get("verdict", "UNKNOWN")),
        },
    )

    logger.info(
        "Report stored | job=%s | pair=%s | key=%s | size=%dB",
        job_id, pair_id, object_key, json_size,
    )

    # ── 3. Write Redis reference (best-effort) ────────────────────────────────
    _write_report_ref_to_redis(job_id, pair_id, object_key, report)

    # ── 4. Publish REPORT_READY event (best-effort) ───────────────────────────
    _publish_report_event(job_id, pair_id, object_key, report)

    return object_key


def fetch_source_from_minio(object_key: str, bucket: str | None = None) -> str:
    """
    Fetch a submission's source code (its document) from MinIO.

    The hash worker uploads the source of every flagged file to
    extracted/{jobId}/{filename} in the codeguard-reports bucket.

    Args:
        object_key: MinIO object key (e.g. "extracted/job-001/alice.cpp").
        bucket:     Optional bucket override. Defaults to codeguard-reports.

    Returns:
        Decoded source string (UTF-8 with latin-1 fallback).

    Raises:
        S3Error: If the object doesn't exist or MinIO is unreachable.
    """
    target_bucket = bucket or BUCKET_REPORTS
    minio    = get_minio()
    response = minio.get_object(target_bucket, object_key)
    try:
        raw_bytes = response.read()
    finally:
        response.close()
        response.release_conn()

    # UTF-8 first, latin-1 fallback (same strategy as hash-worker ast_engine.py)
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("latin-1")


def update_job_ai_status(
    job_id: str,
    status: str,
    progress: int,
    message: str,
) -> None:
    """
    Update the top-level job status hash in Redis during AI analysis.
    Mirrors the same HSET pattern used by hash-worker state.py.
    Also publishes to the job's event channel for WebSocket fan-out.
    """
    try:
        r   = get_redis()
        key = f"job:{job_id}:status"
        r.hset(key, mapping={
            "status":     status,
            "progress":   str(progress),
            "message":    message,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        r.expire(key, JOB_STATUS_TTL)   # refreshed on every update

        r.publish(f"job:{job_id}:events", json.dumps({
            "jobId":     job_id,
            "status":    status,
            "progress":  progress,
            "message":   message,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }))

    except Exception as e:
        # Non-fatal — broad catch includes OSError, ConnectionRefusedError
        logger.warning("Redis status update failed (non-fatal) | job=%s: %s", job_id, e)


def mark_pairs_done(job_id: str, pair_ids: list[str]) -> tuple[str, int, int]:
    """
    Record that these pairs have a stored report and advance the job.

    Moves progress through 70–99% while pairs finish and sets COMPLETE (100%)
    when the number of finished pairs reaches ``pairs_total`` (written by the
    hash-worker before it produced the pairs). Idempotent per pair ID.

    Returns:
        (status, pairs_done, pairs_total) after the update. The status is
        returned unchanged when the job is not in AI_ANALYSIS (e.g. FAILED).

    Raises:
        redis.RedisError / OSError: propagated — job completion depends on it.
    """
    global _mark_done_script
    if not pair_ids:
        raise ValueError("mark_pairs_done needs at least one pair id")
    r = get_redis()
    if _mark_done_script is None:
        _mark_done_script = r.register_script(_MARK_DONE_LUA)

    status, done, total = _mark_done_script(
        keys=[f"job:{job_id}:status", f"job:{job_id}:ai_done"],
        args=[
            job_id,
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            JOB_STATUS_TTL,
            AI_PROGRESS_START,
            f"job:{job_id}:events",
            *pair_ids,
        ],
    )
    return str(status), int(done), int(total)


def done_pairs(job_id: str) -> set[str]:
    """Pair IDs of *job_id* that already have a stored report."""
    return set(get_redis().smembers(f"job:{job_id}:ai_done"))


def mark_job_failed(job_id: str, message: str) -> bool:
    """Set the job to FAILED if it is still in AI_ANALYSIS.

    Used when a batch of pairs is given up on (sent to the dead-letter topic):
    without it the job would wait in AI_ANALYSIS forever.

    Returns:
        True if the job was failed, False if its status was left alone.
    """
    global _fail_job_script
    r = get_redis()
    if _fail_job_script is None:
        _fail_job_script = r.register_script(_FAIL_JOB_LUA)
    result = _fail_job_script(
        keys=[f"job:{job_id}:status"],
        args=[
            job_id,
            message,
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            JOB_STATUS_TTL,
            f"job:{job_id}:events",
        ],
    )
    return int(result) == 1


class ReportStore:
    """MinIO + Redis implementation of the ai-worker handler's storage needs."""

    def fetch_source(self, bucket: str, object_key: str) -> str | None:
        """Return the source, or None if the object does not exist."""
        try:
            return fetch_source_from_minio(object_key, bucket)
        except S3Error as e:
            if e.code in ("NoSuchKey", "NoSuchBucket"):
                return None
            raise

    def store_report(self, job_id: str, pair_id: str, report: dict[str, Any]) -> str:
        return store_report(job_id, pair_id, report)

    def mark_pairs_done(self, job_id: str, pair_ids: list[str]) -> tuple[str, int, int]:
        return mark_pairs_done(job_id, pair_ids)

    def done_pairs(self, job_id: str) -> set[str]:
        return done_pairs(job_id)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _write_report_ref_to_redis(
    job_id: str,
    pair_id: str,
    object_key: str,
    report: dict[str, Any],
) -> None:
    """Write a compact report reference to Redis (best-effort)."""
    try:
        r   = get_redis()
        key = f"job:{job_id}:report:{pair_id}"

        r.hset(key, mapping={
            "pairId":     pair_id,
            "jobId":      job_id,
            "objectKey":  object_key,
            "verdict":    str(report.get("verdict", "UNKNOWN")),
            "confidence": str(report.get("confidence", 0.0)),
            "needsReview": "1" if report.get("needs_review") else "0",
            "isFallback": "1" if report.get("is_fallback") else "0",
            "storedAt":   time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        r.expire(key, REPORT_TTL)

    except Exception as e:
        # Non-fatal — report is in MinIO regardless. Catching broadly because
        # connection errors (OSError, ConnectionRefusedError) are not RedisError subclasses.
        logger.warning(
            "Redis report ref write failed (non-fatal) | pair=%s: %s", pair_id, e,
        )


def _publish_report_event(
    job_id: str,
    pair_id: str,
    object_key: str,
    report: dict[str, Any],
) -> None:
    """
    Publish a REPORT_READY event to job's Redis Pub/Sub channel.
    The API gateway bridges this to the WebSocket subscriber (Phase 5).
    progress=-1 signals a pair completion event (not job-level progress).
    """
    try:
        r = get_redis()
        r.publish(f"job:{job_id}:events", json.dumps({
            "jobId":        job_id,
            "status":       "AI_ANALYSIS",
            "progress":     -1,
            "message":      f"Forensic report ready: {pair_id}",
            "timestamp":    time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "eventSubtype": "REPORT_READY",
            "pairId":       pair_id,
            "reportKey":    object_key,
            "verdict":      str(report.get("verdict", "UNKNOWN")),
        }))

    except Exception as e:
        # Non-fatal — broad catch for connection errors outside RedisError hierarchy
        logger.warning(
            "Redis publish failed (non-fatal) | pair=%s: %s", pair_id, e,
        )
