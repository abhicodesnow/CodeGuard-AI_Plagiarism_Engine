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
        file_a="alice",
        file_b="bob",
        score=0.847,
    )
    json_dict = dataclasses.asdict(event)
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, fields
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

# Schema 2: pairs of submissions instead of pairs of files; the similarity
# is 2|A∩B| / (|A|+|B|) instead of Jaccard; containment, shared fingerprints,
# files, line counts and matching passages added. Schema 1 events still parse
# (the new fields take their defaults).
SUSPICIOUS_PAIR_SCHEMA_VERSION = 2

MATCH_KEYS = ("startA", "endA", "startB", "endB")


@dataclass
class SuspiciousPairEvent:
    """Produced by hash-worker, consumed by ai-worker.

    A pair of *submissions*: everything one student handed in (a top-level
    folder of the upload, a ZIP inside it, or a file at its top level). Each
    submission's source is one document: its only file, or all of its files
    one after another under ``// ===== path =====`` header lines. Line numbers
    refer to those documents.

    Partition key: jobId
    Topic: suspicious-pairs
    """

    schemaVersion: int
    eventType: str
    jobId: str
    pairId: str
    fileAName: str             # submission name, e.g. "alice" (or "alice.cpp" for a lone file)
    fileBName: str
    fileAObjectKey: str        # its document in the REPORTS bucket (see extracted_file_key)
    fileBObjectKey: str
    similarityScore: float     # 2|A∩B| / (|A|+|B|) of the fingerprints left after filtering
    fingerprintSizeA: int      # |A|, |B|
    fingerprintSizeB: int
    detectedAt: str
    containmentScore: float = 0.0          # |A∩B| / min(|A|, |B|)
    sharedFingerprints: int = 0            # |A∩B|
    filesA: list[str] = field(default_factory=list)   # files of each submission, in document order
    filesB: list[str] = field(default_factory=list)
    linesA: int = 0                        # lines of each document
    linesB: int = 0
    matchedLinesA: int = 0                 # lines of each document inside a match
    matchedLinesB: int = 0
    # Matching passages: lines startA–endA of A match lines startB–endB of B
    # (1-based, inclusive), in A's order.
    matches: list[dict[str, int]] = field(default_factory=list)
    # The pair's place in the job's pairs, most similar first (1-based); the
    # ai-worker gives AI verdicts to the first LLM_MAX_PAIRS_PER_JOB. 0: unknown
    # (an event from a hash-worker older than this field).
    rank: int = 0

    @classmethod
    def create(
        cls,
        job_id: str,
        file_a: str,
        file_b: str,
        score: float,
        fp_size_a: int = 0,
        fp_size_b: int = 0,
        *,
        containment: float = 0.0,
        shared: int = 0,
        files_a: list[str] | None = None,
        files_b: list[str] | None = None,
        lines_a: int = 0,
        lines_b: int = 0,
        matched_lines_a: int = 0,
        matched_lines_b: int = 0,
        matches: list[dict[str, int]] | None = None,
        rank: int = 0,
    ) -> SuspiciousPairEvent:
        """Factory method with sensible defaults."""
        return cls(
            schemaVersion=SUSPICIOUS_PAIR_SCHEMA_VERSION,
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
            containmentScore=round(containment, 6),
            sharedFingerprints=shared,
            filesA=list(files_a or []),
            filesB=list(files_b or []),
            linesA=lines_a,
            linesB=lines_b,
            matchedLinesA=matched_lines_a,
            matchedLinesB=matched_lines_b,
            matches=[dict(m) for m in matches or []],
            rank=rank,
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
            fingerprintSizeA=_int(payload.get("fingerprintSizeA")),
            fingerprintSizeB=_int(payload.get("fingerprintSizeB")),
            detectedAt=str(payload.get("detectedAt", "")),
            containmentScore=_float(payload.get("containmentScore")),
            sharedFingerprints=_int(payload.get("sharedFingerprints")),
            filesA=_strings(payload.get("filesA")),
            filesB=_strings(payload.get("filesB")),
            linesA=_int(payload.get("linesA")),
            linesB=_int(payload.get("linesB")),
            matchedLinesA=_int(payload.get("matchedLinesA")),
            matchedLinesB=_int(payload.get("matchedLinesB")),
            matches=parse_matches(payload.get("matches")),
            rank=_int(payload.get("rank")),
        )


def _int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _strings(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def parse_matches(value: Any) -> list[dict[str, int]]:
    """Matching passages from an untrusted payload: well-formed ones only."""
    if not isinstance(value, list):
        return []
    matches: list[dict[str, int]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            m = {k: int(item[k]) for k in MATCH_KEYS}
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= m["startA"] <= m["endA"] and 1 <= m["startB"] <= m["endB"]:
            matches.append(m)
    return matches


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
#   codeguard-submissions  submissions/{jobId}.zip              raw uploads (30-day expiry)
#                          submissions/{jobId}-base.{ext}       starter code: a ZIP or one
#                                                               source file (30-day expiry)
#                          results/{jobId}.json                 hash-stage summary
#   codeguard-reports      extracted/{jobId}/{submission}       documents of flagged
#                                                               submissions (7-day expiry)
#                          reports/{jobId}/{pairId}.json        forensic reports (90-day expiry)


def submission_key(job_id: str) -> str:
    """MinIO object key for a submission ZIP (submissions bucket)."""
    return f"submissions/{job_id}.zip"


def base_code_key(job_id: str, extension: str) -> str:
    """MinIO object key for a job's starter code (submissions bucket).

    *extension* is the upload's (``.zip``, ``.cpp``, ...): the hash-worker
    reads a ``.zip`` as a ZIP and anything else as one source file.
    """
    return f"submissions/{job_id}-base{extension.lower()}"


def results_key(job_id: str) -> str:
    """MinIO object key for the hash-stage result summary (submissions bucket)."""
    return f"results/{job_id}.json"


def extracted_file_key(job_id: str, filename: str) -> str:
    """MinIO object key for a flagged submission's document (reports bucket)."""
    return f"extracted/{job_id}/{safe_member_path(filename)}"


def forensic_report_key(job_id: str, pair_id: str) -> str:
    """MinIO object key for a forensic analysis report (reports bucket)."""
    return f"reports/{job_id}/{pair_id}.json"


# ── Redis key conventions ─────────────────────────────────────────────────────
#
# job:{jobId}:status          Hash   status, progress, message, updated_at, job_id,
#                                    label, total_files, total_submissions,
#                                    skipped_files, base_fingerprints (only with
#                                    starter code), common_fingerprints,
#                                    pairs_total, pairs_done
# job:{jobId}:events          PubSub status events (bridged to GraphQL subscriptions)
# job:{jobId}:pairs           List   pair IDs, highest similarity first
# job:{jobId}:pair:{pairId}   Hash   fileAName, fileBName, similarityScore,
#                                    containmentScore, sharedFingerprints,
#                                    matchedLinesA/B, linesA/B, filesA/B (JSON), ...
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
