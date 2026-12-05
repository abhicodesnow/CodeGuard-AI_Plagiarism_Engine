"""Codeguard service contract — Python equivalent of shared/types/index.ts.

This module is the single source of truth for everything that crosses a
service boundary on the Python side:

* Kafka event payloads (``SuspiciousPairEvent``, ``JobStatusEvent``)
* MinIO object-key conventions
* Redis key conventions and the job-status hash fields

Both workers import it (the Dockerfiles copy it next to the worker code), and
``shared/types/index.ts`` mirrors it for the TypeScript services. Field names
are camelCase because they are serialised to JSON as-is.

Usage:
    from schemas import SuspiciousPairEvent

    event = SuspiciousPairEvent.create(
        job_id="abc-123",
        file_a="alice/main.cpp",
        file_b="bob/main.cpp",
        score=0.847,
    )
    json_dict = dataclasses.asdict(event)
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Identifiers ───────────────────────────────────────────────────────────────


def make_pair_id(job_id: str, file_a: str, file_b: str) -> str:
    """Deterministic pair ID, independent of argument order.

    The job ID is part of the hash, so the same two filenames in two different
    jobs never collide in Redis or MinIO.
    """
    pair_key = "|".join(sorted([file_a, file_b]))
    return hashlib.sha256(f"{job_id}:{pair_key}".encode()).hexdigest()[:12]


def safe_member_path(filename: str) -> str:
    """Normalise a path taken from inside a ZIP so it is safe as an object key.

    Drops empty, ``.`` and ``..`` segments and converts backslashes, so
    ``../../etc/x.cpp`` becomes ``etc/x.cpp``.
    """
    parts = [p for p in filename.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    return "/".join(parts) or "unnamed"


# ── Topic: suspicious-pairs ───────────────────────────────────────────────────


@dataclass
class SuspiciousPairEvent:
    """Produced by hash-worker, consumed by ai-worker.

    Partition key: jobId
    Topic: suspicious-pairs
    """

    schemaVersion: int
    eventType: str
    jobId: str
    pairId: str
    fileAName: str
    fileBName: str
    fileAObjectKey: str        # key in the REPORTS bucket (see extracted_file_key)
    fileBObjectKey: str
    similarityScore: float
    fingerprintSizeA: int
    fingerprintSizeB: int
    detectedAt: str

    @classmethod
    def create(
        cls,
        job_id: str,
        file_a: str,
        file_b: str,
        score: float,
        fp_size_a: int = 0,
        fp_size_b: int = 0,
    ) -> SuspiciousPairEvent:
        """Factory method with sensible defaults."""
        return cls(
            schemaVersion=1,
            eventType="SUSPICIOUS_PAIR",
            jobId=job_id,
            pairId=make_pair_id(job_id, file_a, file_b),
            fileAName=file_a,
            fileBName=file_b,
            fileAObjectKey=extracted_file_key(job_id, file_a),
            fileBObjectKey=extracted_file_key(job_id, file_b),
            similarityScore=round(score, 6),
            fingerprintSizeA=fp_size_a,
            fingerprintSizeB=fp_size_b,
            detectedAt=_utc_now(),
        )

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SuspiciousPairEvent:
        """Validate a decoded Kafka payload and build the event.

        Raises:
            ValueError: if a required field is missing or has the wrong type.
        """
        required = ("jobId", "pairId", "fileAName", "fileBName", "similarityScore")
        missing = [k for k in required if payload.get(k) in (None, "")]
        if missing:
            raise ValueError(f"SuspiciousPairEvent missing required fields: {missing}")

        job_id = str(payload["jobId"])
        file_a = str(payload["fileAName"])
        file_b = str(payload["fileBName"])
        try:
            score = float(payload["similarityScore"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"similarityScore is not a number: {payload['similarityScore']!r}") from exc

        return cls(
            schemaVersion=int(payload.get("schemaVersion", 1)),
            eventType=str(payload.get("eventType", "SUSPICIOUS_PAIR")),
            jobId=job_id,
            pairId=str(payload["pairId"]),
            fileAName=file_a,
            fileBName=file_b,
            fileAObjectKey=str(payload.get("fileAObjectKey") or extracted_file_key(job_id, file_a)),
            fileBObjectKey=str(payload.get("fileBObjectKey") or extracted_file_key(job_id, file_b)),
            similarityScore=score,
            fingerprintSizeA=int(payload.get("fingerprintSizeA", 0) or 0),
            fingerprintSizeB=int(payload.get("fingerprintSizeB", 0) or 0),
            detectedAt=str(payload.get("detectedAt", "")),
        )


SUSPICIOUS_PAIR_FIELDS = tuple(f.name for f in fields(SuspiciousPairEvent))


@dataclass
class JobStatusEvent:
    """Published to job-lifecycle topic for real-time monitoring.

    Partition key: jobId
    Topic: job-lifecycle
    """

    schemaVersion: int
    eventType: str
    jobId: str
    status: str
    progress: int
    message: str
    timestamp: str

    @classmethod
    def create(
        cls,
        job_id: str,
        status: str,
        progress: int = 0,
        message: str = "",
    ) -> JobStatusEvent:
        return cls(
            schemaVersion=1,
            eventType="JOB_STATUS",
            jobId=job_id,
            status=status,
            progress=progress,
            message=message,
            timestamp=_utc_now(),
        )


# ── Topic constants ───────────────────────────────────────────────────────────

TOPIC_SUBMISSIONS      = "submissions"
TOPIC_SUSPICIOUS_PAIRS = "suspicious-pairs"
TOPIC_FORENSIC_RESULTS = "forensic-results"
TOPIC_JOB_LIFECYCLE    = "job-lifecycle"
TOPIC_DEAD_LETTER      = "dead-letter"

# ── MinIO path conventions ────────────────────────────────────────────────────
#
# Buckets (created by infra/minio/init-buckets.sh):
#   codeguard-submissions  submissions/{jobId}.zip        raw uploads (30-day expiry)
#                          results/{jobId}.json           hash-stage summary
#   codeguard-reports      extracted/{jobId}/{filename}   sources of flagged files (7-day expiry)
#                          reports/{jobId}/{pairId}.json  forensic reports (90-day expiry)


def submission_key(job_id: str) -> str:
    """MinIO object key for a submission ZIP (submissions bucket)."""
    return f"submissions/{job_id}.zip"


def results_key(job_id: str) -> str:
    """MinIO object key for the hash-stage result summary (submissions bucket)."""
    return f"results/{job_id}.json"


def extracted_file_key(job_id: str, filename: str) -> str:
    """MinIO object key for an extracted source file (reports bucket)."""
    return f"extracted/{job_id}/{safe_member_path(filename)}"


def forensic_report_key(job_id: str, pair_id: str) -> str:
    """MinIO object key for a forensic analysis report (reports bucket)."""
    return f"reports/{job_id}/{pair_id}.json"


# ── Redis key conventions ─────────────────────────────────────────────────────
#
# job:{jobId}:status          Hash   status, progress, message, updated_at, job_id,
#                                    label, total_files, skipped_files,
#                                    candidate_pairs, pairs_total, pairs_done
# job:{jobId}:events          PubSub status events (bridged to GraphQL subscriptions)
# job:{jobId}:pairs           List   pair IDs, highest similarity first
# job:{jobId}:pair:{pairId}   Hash   fileAName, fileBName, similarityScore, ...
# job:{jobId}:report:{pairId} Hash   verdict, confidence, objectKey, needsReview ("1"/"0"), ...
# job:{jobId}:ai_done         Set    pair IDs whose report has been stored

# Progress (0–100) at which AI analysis starts; the ai-worker moves it to 99
# as pairs finish and the final COMPLETE sets 100.
AI_PROGRESS_START = 70


def job_status_key(job_id: str) -> str:
    return f"job:{job_id}:status"


def job_events_channel(job_id: str) -> str:
    return f"job:{job_id}:events"


def job_pairs_key(job_id: str) -> str:
    return f"job:{job_id}:pairs"


def pair_meta_key(job_id: str, pair_id: str) -> str:
    return f"job:{job_id}:pair:{pair_id}"


def pair_report_key(job_id: str, pair_id: str) -> str:
    return f"job:{job_id}:report:{pair_id}"


def job_ai_done_key(job_id: str) -> str:
    return f"job:{job_id}:ai_done"
