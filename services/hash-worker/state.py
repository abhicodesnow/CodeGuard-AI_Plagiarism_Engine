"""Redis-based job state management for Codeguard pipeline.

Infrastructure-only module — never imports from pipeline.py or algorithm files.
Provides status tracking, TTL-managed keys, and pub/sub event publishing.

Redis key patterns:
    job:{jobId}:status  → Hash  (HSET/HGETALL) — point-in-time queries
    job:{jobId}:pairs   → List  (RPUSH/LRANGE) — pair IDs for AI worker
    job:{jobId}:events  → Pub/Sub channel     — real-time WebSocket delivery
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

import redis as redis_lib

logger = logging.getLogger(__name__)


class JobStatus(str, Enum):
    """Pipeline job lifecycle states.

    Transition ownership:
        PENDING      → set by api-gateway when JOB_CREATED is published
        EXTRACTING   → set by hash-worker when ZIP download from MinIO starts
        PARSING      → set by hash-worker when tree-sitter AST loop starts
        HASHING      → set by hash-worker when Winnowing fingerprinting starts
        COMPARING    → set by hash-worker when the submissions are compared
        AI_ANALYSIS  → set by hash-worker when it hands the pairs to the ai-worker
        COMPLETE     → set by ai-worker after the last report is stored
                       (by hash-worker when no pair was flagged)
        FAILED       → set by either worker on unrecoverable error

    A worker that restarts mid-job redoes its stage, so the status can move
    back (e.g. COMPARING → EXTRACTING) while that happens.
    """

    PENDING     = "PENDING"
    EXTRACTING  = "EXTRACTING"
    PARSING     = "PARSING"
    HASHING     = "HASHING"
    COMPARING   = "COMPARING"
    AI_ANALYSIS = "AI_ANALYSIS"
    COMPLETE    = "COMPLETE"
    FAILED      = "FAILED"


# ── TTL Constants ─────────────────────────────────────────────────────────────
# A job's records live as long as its reports in MinIO (reports/ expire after
# 90 days, infra/minio/init-buckets.sh), so a job page never disappears while
# its reports still exist. Same in ai-worker report_store.py and api-gateway
# redis/client.ts.
JOB_STATUS_TTL_SECONDS = 86_400 * 90   # refreshed on every update
JOB_PAIRS_TTL_SECONDS  = 86_400 * 90
HASH_ATTEMPTS_TTL_SECONDS = 86_400     # retry bookkeeping of the hash stage only


class JobStateManager:
    """Manages job state in Redis.

    Key patterns:
        ``job:{job_id}:status`` → Redis Hash (HSET/HGETALL)
        ``job:{job_id}:pairs``  → Redis List (RPUSH/LRANGE)
        ``job:{job_id}:events`` → Pub/Sub channel
    """

    def __init__(self, redis_url: str = "redis://localhost:6379") -> None:
        self._client: redis_lib.Redis[str] = redis_lib.from_url(
            redis_url, decode_responses=True,
        )

    def update_status(
        self,
        job_id: str,
        status: JobStatus,
        progress: int = 0,
        message: str = "",
        detail: str | None = None,
        extra: Mapping[str, object] | None = None,
    ) -> None:
        """Write job status to Redis Hash and publish to Pub/Sub.

        Redis Hash ``job:{jobId}:status``:
            Fields: status, progress, message, updated_at, job_id, plus any
            ``extra`` fields (e.g. total_files, pairs_total)
            TTL: refreshed to JOB_STATUS_TTL_SECONDS (90 days) on every call

        Pub/Sub ``job:{jobId}:events``:
            Payload: JSON with jobId, status, progress, message, timestamp.
            The API gateway subscribes and bridges it to GraphQL subscriptions.
        """
        key = f"job:{job_id}:status"
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        # Use detail as message fallback for backward compat
        msg = message or detail or ""

        mapping: dict[str, str] = {k: str(v) for k, v in (extra or {}).items()}
        mapping.update({
            "status":     status.value,
            "progress":   str(progress),
            "message":    msg,
            "updated_at": now,
            "job_id":     job_id,
        })

        # Atomic hash update
        self._client.hset(key, mapping=mapping)
        self._client.expire(key, JOB_STATUS_TTL_SECONDS)

        # Pub/Sub publish (fire-and-forget — no error if nobody subscribed)
        channel = f"job:{job_id}:events"
        payload = json.dumps({
            "jobId":     job_id,
            "status":    status.value,
            "progress":  progress,
            "message":   msg,
            "timestamp": now,
        })
        self._client.publish(channel, payload)
        logger.debug("State: job=%s status=%s progress=%d", job_id, status.value, progress)

    def get_status(self, job_id: str) -> dict[str, Any] | None:
        """Retrieve current job status from Redis Hash.

        Returns None if job does not exist (expired or never created).
        """
        key = f"job:{job_id}:status"
        result = self._client.hgetall(key)
        return result if result else None

    def publish_event(self, job_id: str, payload: dict[str, Any]) -> None:
        """Publish to Redis channel ``job:{job_id}:events``.

        Fire-and-forget — does not wait for subscribers.
        """
        channel = f"job:{job_id}:events"
        self._client.publish(channel, json.dumps(payload))

    def set_job_pairs(self, job_id: str, pair_ids: list[str]) -> None:
        """Store the list of suspicious pair IDs for this job.

        Used by the AI worker to enumerate which pairs need forensic analysis.
        """
        key = f"job:{job_id}:pairs"
        if pair_ids:
            self._client.delete(key)
            self._client.rpush(key, *pair_ids)
            self._client.expire(key, JOB_PAIRS_TTL_SECONDS)

    def get_job_pairs(self, job_id: str) -> list[str]:
        """Retrieve all suspicious pair IDs for a job."""
        return self._client.lrange(f"job:{job_id}:pairs", 0, -1)

    def store_pairs(self, job_id: str, pairs: Sequence[Mapping[str, Any]]) -> None:
        """Store suspicious pairs so the API gateway can list them.

        Writes, in one round trip:
            ``job:{jobId}:pairs``          List of pair IDs, highest score first
            ``job:{jobId}:pair:{pairId}``  Hash with the submission names, scores,
                                           fingerprint counts, matched lines and
                                           files (``filesA``/``filesB`` as JSON)
        Also clears ``job:{jobId}:ai_done`` so a re-run of the job counts its
        AI progress from zero. ``pairs`` are SuspiciousPairEvent dicts.
        """
        ordered = sorted(pairs, key=lambda p: float(p["similarityScore"]), reverse=True)
        pipe = self._client.pipeline(transaction=True)
        pipe.delete(f"job:{job_id}:pairs", f"job:{job_id}:ai_done")
        for pair in ordered:
            meta_key = f"job:{job_id}:pair:{pair['pairId']}"
            pipe.delete(meta_key)       # a re-run must not keep an earlier run's fields
            pipe.hset(meta_key, mapping={
                "pairId":             str(pair["pairId"]),
                "fileAName":          str(pair["fileAName"]),
                "fileBName":          str(pair["fileBName"]),
                "similarityScore":    str(pair["similarityScore"]),
                "containmentScore":   str(pair.get("containmentScore", 0.0)),
                "sharedFingerprints": str(pair.get("sharedFingerprints", 0)),
                "fingerprintSizeA":   str(pair.get("fingerprintSizeA", 0)),
                "fingerprintSizeB":   str(pair.get("fingerprintSizeB", 0)),
                "linesA":             str(pair.get("linesA", 0)),
                "linesB":             str(pair.get("linesB", 0)),
                "matchedLinesA":      str(pair.get("matchedLinesA", 0)),
                "matchedLinesB":      str(pair.get("matchedLinesB", 0)),
                "filesA":             json.dumps(list(pair.get("filesA") or [])),
                "filesB":             json.dumps(list(pair.get("filesB") or [])),
            })
            pipe.expire(meta_key, JOB_PAIRS_TTL_SECONDS)
        if ordered:
            pipe.rpush(f"job:{job_id}:pairs", *[str(p["pairId"]) for p in ordered])
            pipe.expire(f"job:{job_id}:pairs", JOB_PAIRS_TTL_SECONDS)
        pipe.execute()

    def start_attempt(self, job_id: str) -> int:
        """Count one more attempt at the hash stage of *job_id*; returns the count.

        Kept in ``job:{jobId}:hash_attempts`` (24h TTL). Counting in Redis
        rather than in memory means a worker that crashes on a job, again and
        again, still reaches the limit across restarts.
        """
        key = f"job:{job_id}:hash_attempts"
        pipe = self._client.pipeline(transaction=True)
        pipe.incr(key)
        pipe.expire(key, HASH_ATTEMPTS_TTL_SECONDS)
        count, _ = pipe.execute()
        return int(count)

    def mark_handed_off(self, job_id: str) -> None:
        """Record that the hash stage finished: every pair is acknowledged by
        Kafka (or the job is COMPLETE). Written last, so its presence proves a
        redelivered JOB_CREATED has nothing left to do."""
        key = f"job:{job_id}:status"
        self._client.hset(key, "handed_off", "1")
        self._client.expire(key, JOB_STATUS_TTL_SECONDS)

    def is_handed_off(self, job_id: str) -> bool:
        """True if the hash stage of *job_id* already finished (see mark_handed_off).

        AI_ANALYSIS alone is not enough: it is set before the pairs are produced.
        COMPLETE is: it is only reached once every pair is analysed.
        """
        handed_off, status = self._client.hmget(
            f"job:{job_id}:status", ["handed_off", "status"],
        )
        return handed_off == "1" or status == JobStatus.COMPLETE.value

    def health_check(self) -> bool:
        """Return True if Redis responds to PING. Never raises."""
        try:
            return bool(self._client.ping())
        except Exception:
            return False
