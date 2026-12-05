"""Kafka message handler — glue layer between infra and algorithm.

Receives a ``JOB_CREATED`` event payload and runs the hash stage:
    validate → extract → parse → hash → compare → persist → publish

The pipeline itself (:func:`run_hash_stage`) is shared with the CLI in
``main.py``; the two differ only in how the job is finished:

* Kafka mode (:func:`handle_job_created`) hands the flagged pairs to the
  ai-worker and leaves the job in ``AI_ANALYSIS``. The ai-worker sets
  ``COMPLETE`` once every pair has a report. A job with no flagged pairs is
  ``COMPLETE`` straight away.
* CLI mode marks the job ``COMPLETE`` itself (no AI stage).

This module imports from both infrastructure (kafka_client, state, minio_client)
and algorithm modules (pipeline, lsh_index, comparator) — that is expected.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any


def _ensure_shared_on_path() -> None:
    """Make ``shared/schemas.py`` importable.

    In the Docker image it is copied next to this file; in a source checkout it
    lives in ``<repo>/shared``.
    """
    here = Path(__file__).resolve().parent
    if (here / "schemas.py").exists():
        return
    for parent in here.parents:
        shared = parent / "shared"
        if (shared / "schemas.py").exists():
            if str(shared) not in sys.path:
                sys.path.insert(0, str(shared))
            return


_ensure_shared_on_path()

from comparator import compare_candidates  # noqa: E402
from lsh_index import LSHIndex  # noqa: E402
from minio_client import MinIOClient  # noqa: E402
from pipeline import process_batch  # noqa: E402
from schemas import (  # noqa: E402
    AI_PROGRESS_START,
    SuspiciousPairEvent,
    results_key,
)
from state import JobStateManager, JobStatus  # noqa: E402

if TYPE_CHECKING:
    from kafka_client import HashWorkerKafkaClient

logger = logging.getLogger("codeguard.handler")

# How long to wait for Kafka to acknowledge the suspicious-pair messages.
_PRODUCE_TIMEOUT_SECONDS = 30.0


@dataclass
class WorkerConfig:
    """Pipeline configuration — loaded from environment variables."""

    bucket: str = "codeguard-submissions"
    reports_bucket: str = "codeguard-reports"
    threshold: float = 0.6
    lsh_threshold: float = 0.5
    lsh_num_perm: int = 128
    max_file_bytes: int = 500_000

    @classmethod
    def from_env(cls) -> WorkerConfig:
        """Build config from environment variables with sensible defaults."""
        return cls(
            bucket=os.getenv("MINIO_BUCKET_SUBMISSIONS", "codeguard-submissions"),
            reports_bucket=os.getenv("MINIO_BUCKET_REPORTS", "codeguard-reports"),
            threshold=float(os.getenv("SUSPICIOUS_PAIR_THRESHOLD", "0.6")),
            lsh_threshold=float(os.getenv("LSH_THRESHOLD", "0.5")),
            lsh_num_perm=int(os.getenv("LSH_NUM_PERM", "128")),
            max_file_bytes=int(os.getenv("MAX_FILE_BYTES", "500000")),
        )


@dataclass
class HashStageResult:
    """Outcome of :func:`run_hash_stage` for one job."""

    job_id: str
    pairs: list[SuspiciousPairEvent]
    files_parsed: int
    skipped: list[str]
    candidate_pairs: int
    total_possible_pairs: int
    elapsed_seconds: float
    result_key: str

    def status_fields(self) -> dict[str, object]:
        """Stats written into the ``job:{jobId}:status`` hash."""
        return {
            "total_files":     self.files_parsed,
            "skipped_files":   len(self.skipped),
            "candidate_pairs": self.candidate_pairs,
            "pairs_total":     len(self.pairs),
            "pairs_done":      0,
        }


def resolve_threshold(raw: object, default: float) -> float:
    """Use the job's own similarity threshold when it is a valid 0–1 number."""
    if raw is None or isinstance(raw, bool):
        return default
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        logger.warning("Ignoring invalid similarityThreshold %r — using %.2f", raw, default)
        return default
    if not 0.0 <= value <= 1.0:
        logger.warning("similarityThreshold %.3f outside [0, 1] — using %.2f", value, default)
        return default
    return value


def run_hash_stage(
    *,
    job_id: str,
    bucket: str,
    zip_key: str,
    threshold: float,
    state: JobStateManager,
    minio: MinIOClient,
    config: WorkerConfig,
) -> HashStageResult:
    """Run extraction → parsing → fingerprinting → comparison for one job.

    On return, the result summary is in MinIO, the sources of every flagged file
    are in the reports bucket, and the pair list + metadata are in Redis. The
    job is left in ``COMPARING``; the caller decides how to finish it.

    Raises:
        ValueError: unusable input (no C/C++ files, fewer than 2 parseable
            files). The job status is set to ``FAILED`` before raising.
        Exception: infrastructure errors propagate (the caller marks FAILED).
    """
    t_start = time.perf_counter()

    # ── Extract ──────────────────────────────────────────────────────
    state.update_status(
        job_id, JobStatus.EXTRACTING, progress=2,
        message="Streaming ZIP from MinIO",
    )

    files: dict[str, str] = {}
    for entry in minio.stream_cpp_files(bucket, zip_key, max_file_bytes=config.max_file_bytes):
        files[entry.filename] = entry.source_code

    if not files:
        state.update_status(
            job_id, JobStatus.FAILED, progress=0,
            message="No C/C++ source files (.cpp .cc .cxx .c .h .hpp) found in ZIP",
        )
        raise ValueError(f"No C/C++ files in ZIP: {bucket}/{zip_key}")

    # ── Parse + fingerprint ──────────────────────────────────────────
    state.update_status(
        job_id, JobStatus.PARSING, progress=10,
        message=f"Parsing {len(files)} files",
    )
    batch = process_batch(files, max_bytes=config.max_file_bytes)

    if batch.processed < 2:
        state.update_status(
            job_id, JobStatus.FAILED, progress=0,
            message=(
                f"Need at least 2 parseable C/C++ files to compare; got {batch.processed} "
                f"({len(batch.skipped)} skipped)"
            ),
        )
        raise ValueError(f"Fewer than 2 parseable files in {bucket}/{zip_key}")

    state.update_status(
        job_id, JobStatus.HASHING, progress=40,
        message=f"{batch.processed} files fingerprinted, {len(batch.skipped)} skipped",
    )

    # ── Compare: LSH pre-filter, then exact Jaccard ──────────────────
    total_possible = batch.processed * (batch.processed - 1) // 2
    lsh = LSHIndex(threshold=config.lsh_threshold, num_perm=config.lsh_num_perm)
    candidates = lsh.get_all_candidates(batch.fingerprints)

    state.update_status(
        job_id, JobStatus.COMPARING, progress=55,
        message=f"Comparing {len(candidates)} candidate pairs (of {total_possible} possible)",
    )

    flagged = compare_candidates(candidates, batch.fingerprints, threshold=threshold)
    pairs = [
        SuspiciousPairEvent.create(
            job_id=job_id,
            file_a=pair.file_a,
            file_b=pair.file_b,
            score=pair.similarity,
            fp_size_a=len(batch.fingerprints.get(pair.file_a, ())),
            fp_size_b=len(batch.fingerprints.get(pair.file_b, ())),
        )
        for pair in flagged
    ]
    pairs.sort(key=lambda p: p.similarityScore, reverse=True)

    # ── Persist ──────────────────────────────────────────────────────
    # Sources of flagged files go to the reports bucket for the ai-worker.
    source_keys: dict[str, str] = {}
    for p in pairs:
        source_keys.setdefault(p.fileAName, p.fileAObjectKey)
        source_keys.setdefault(p.fileBName, p.fileBObjectKey)
    for name, object_key in source_keys.items():
        minio.put_text(config.reports_bucket, object_key, files[name])

    elapsed = time.perf_counter() - t_start
    key = results_key(job_id)
    minio.put_json(bucket=bucket, object_key=key, data={
        "jobId":              job_id,
        "threshold":          threshold,
        "totalFiles":         batch.processed,
        "skipped":            batch.skipped,
        "suspiciousPairs":    [dataclasses.asdict(p) for p in pairs],
        "lshCandidates":      len(candidates),
        "totalPossiblePairs": total_possible,
        "elapsedSeconds":     round(elapsed, 3),
        "completedAt":        datetime.now(timezone.utc).isoformat(),
    })

    state.store_pairs(job_id, [dataclasses.asdict(p) for p in pairs])

    logger.info(
        "[handler] Hash stage done | jobId=%s | files=%d | skipped=%d | candidates=%d | "
        "pairs=%d | threshold=%.2f | elapsed=%.3fs",
        job_id, batch.processed, len(batch.skipped), len(candidates),
        len(pairs), threshold, elapsed,
    )

    return HashStageResult(
        job_id=job_id,
        pairs=pairs,
        files_parsed=batch.processed,
        skipped=batch.skipped,
        candidate_pairs=len(candidates),
        total_possible_pairs=total_possible,
        elapsed_seconds=elapsed,
        result_key=key,
    )


def mark_complete_without_ai(state: JobStateManager, result: HashStageResult) -> None:
    """Finish a job that will not go through AI analysis."""
    if result.pairs:
        message = f"Complete: {len(result.pairs)} suspicious pairs in {result.files_parsed} files"
    else:
        message = f"Complete: no suspicious pairs among {result.files_parsed} files"
    state.update_status(
        result.job_id, JobStatus.COMPLETE, progress=100,
        message=message, extra=result.status_fields(),
    )


async def handle_job_created(
    payload: dict[str, object],
    kafka: HashWorkerKafkaClient,
    state: JobStateManager,
    minio: MinIOClient,
    config: WorkerConfig,
) -> None:
    """Process a JOB_CREATED event (produced by the api-gateway).

    Payload fields used::

        jobId                str   required
        objectKey            str   ZIP key in MinIO (falls back to submissionZipKey)
        bucketName           str   optional, defaults to config.bucket
        similarityThreshold  float optional, defaults to config.threshold

    Error handling:
        - ``ValueError`` (bad payload, unusable ZIP) → re-raised; the Kafka
          client routes it to the DLQ without retrying.
        - Anything else → job marked FAILED, then re-raised for retry.
    """
    job_id = payload.get("jobId")
    zip_key = payload.get("objectKey") or payload.get("submissionZipKey")

    if not job_id or not isinstance(job_id, str):
        raise ValueError("Payload missing required field: jobId")
    if not zip_key or not isinstance(zip_key, str):
        raise ValueError("Payload missing required field: objectKey (or submissionZipKey)")

    bucket = payload.get("bucketName")
    if not bucket or not isinstance(bucket, str):
        bucket = config.bucket
    threshold = resolve_threshold(payload.get("similarityThreshold"), config.threshold)

    logger.info(
        "[handler] Processing JOB_CREATED | jobId=%s | key=%s/%s | threshold=%.2f",
        job_id, bucket, zip_key, threshold,
    )

    try:
        result = run_hash_stage(
            job_id=job_id, bucket=bucket, zip_key=zip_key, threshold=threshold,
            state=state, minio=minio, config=config,
        )

        if not result.pairs:
            mark_complete_without_ai(state, result)
        else:
            # Record the hand-off (pairs_total) BEFORE producing, so the
            # ai-worker can never finish the job before it knows the total.
            state.update_status(
                job_id, JobStatus.AI_ANALYSIS, progress=AI_PROGRESS_START,
                message=f"{len(result.pairs)} suspicious pairs queued for AI analysis",
                extra=result.status_fields(),
            )
            futures: list[Any] = [
                kafka.produce_suspicious_pair(dataclasses.asdict(p), flush=False)
                for p in result.pairs
            ]
            kafka.flush()
            for future in futures:
                future.get(timeout=_PRODUCE_TIMEOUT_SECONDS)  # raises if delivery failed

        kafka.produce_job_complete(job_id, result.result_key)

    except ValueError:
        raise  # status already set to FAILED (or nothing to set) — goes to DLQ
    except Exception as exc:
        state.update_status(
            job_id, JobStatus.FAILED, progress=0,
            message=f"Hash stage error: {type(exc).__name__}: {exc}",
        )
        raise

    logger.info(
        "[handler] Job handed off | jobId=%s | pairs=%d | status=%s",
        job_id, len(result.pairs),
        JobStatus.AI_ANALYSIS.value if result.pairs else JobStatus.COMPLETE.value,
    )
