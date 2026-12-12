"""Kafka message handler — glue layer between infra and algorithm.

Receives a ``JOB_CREATED`` event payload and runs the hash stage:
    validate → extract → group into submissions → fingerprint
             → filter (starter code, common code) → score every pair
             → persist → publish

The pipeline itself (:func:`run_hash_stage`) is shared with the CLI in
``main.py``; the two differ only in how the job is finished:

* Kafka mode (:func:`handle_job_created`) hands the flagged pairs to the
  ai-worker and leaves the job in ``AI_ANALYSIS``. The ai-worker sets
  ``COMPLETE`` once every pair has a report. A job with no flagged pairs is
  ``COMPLETE`` straight away.
* CLI mode marks the job ``COMPLETE`` itself (no AI stage).

This module imports from both infrastructure (kafka_client, state, minio_client)
and the algorithm (pipeline) — that is expected.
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

from minio_client import SOURCE_EXTENSIONS, MinIOClient, ZipLimits, ZipRejected, ZipReport  # noqa: E402
from pipeline import (  # noqa: E402
    DEFAULT_THRESHOLD,
    DetectionParams,
    FlaggedPair,
    build_submissions,
    compare_submissions,
    flag_pairs,
)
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

# A pair's event carries at most this many matching passages (its longest);
# matchedLinesA/B still count all of them.
MAX_MATCHES_PER_PAIR = 200

_SOURCE_KINDS = " ".join(sorted(SOURCE_EXTENSIONS))    # ".c .cc .cpp .cxx .h .hpp .py"


@dataclass
class WorkerConfig:
    """Pipeline configuration — loaded from environment variables."""

    bucket: str = "codeguard-submissions"
    reports_bucket: str = "codeguard-reports"
    threshold: float = DEFAULT_THRESHOLD
    max_file_bytes: int = 500_000
    # More submissions than this in one upload fails the job.
    max_submissions: int = 5_000
    # Attempts at one job (in-process retries and crash restarts) before it is
    # failed and dead-lettered, so a job that kills the worker can't block the queue.
    max_job_attempts: int = 5
    params: DetectionParams = dataclasses.field(default_factory=DetectionParams)
    zip_limits: ZipLimits = dataclasses.field(default_factory=ZipLimits)

    @classmethod
    def from_env(cls) -> WorkerConfig:
        """Build config from environment variables with sensible defaults.

        Raises:
            ValueError: a detection setting is out of range.
        """
        d = DetectionParams()
        return cls(
            bucket=os.getenv("MINIO_BUCKET_SUBMISSIONS", "codeguard-submissions"),
            reports_bucket=os.getenv("MINIO_BUCKET_REPORTS", "codeguard-reports"),
            threshold=float(os.getenv("SUSPICIOUS_PAIR_THRESHOLD", str(DEFAULT_THRESHOLD))),
            max_file_bytes=int(os.getenv("MAX_FILE_BYTES", "500000")),
            max_submissions=int(os.getenv("MAX_SUBMISSIONS", "5000")),
            max_job_attempts=int(os.getenv("MAX_JOB_ATTEMPTS", "5")),
            params=DetectionParams(
                k=int(os.getenv("WINNOW_K", str(d.k))),
                w=int(os.getenv("WINNOW_W", str(d.w))),
                common_fraction=float(os.getenv("COMMON_CODE_FRACTION", str(d.common_fraction))),
                common_minimum=int(os.getenv("COMMON_CODE_MIN_SUBMISSIONS", str(d.common_minimum))),
                min_shared=int(os.getenv("MIN_SHARED_FINGERPRINTS", str(d.min_shared))),
            ),
            zip_limits=ZipLimits.from_env(),
        )


@dataclass
class HashStageResult:
    """Outcome of :func:`run_hash_stage` for one job."""

    job_id: str
    pairs: list[SuspiciousPairEvent]
    submissions: int
    files_parsed: int
    skipped: list[str]
    compared_pairs: int                 # pairs sharing a fingerprint, all scored exactly
    total_possible_pairs: int
    base_fingerprints: int | None       # None: no starter code
    common_fingerprints: int
    elapsed_seconds: float
    result_key: str
    fallback_decoded: list[str] = dataclasses.field(default_factory=list)

    def status_fields(self) -> dict[str, object]:
        """Stats written into the ``job:{jobId}:status`` hash."""
        fields: dict[str, object] = {
            "total_files":         self.files_parsed,
            "total_submissions":   self.submissions,
            "skipped_files":       len(self.skipped),
            "common_fingerprints": self.common_fingerprints,
            "pairs_total":         len(self.pairs),
            "pairs_done":          0,
        }
        if self.base_fingerprints is not None:
            fields["base_fingerprints"] = self.base_fingerprints
        return fields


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


def _fail(state: JobStateManager, job_id: str, message: str) -> None:
    state.update_status(job_id, JobStatus.FAILED, progress=0, message=message)


def read_starter_code(
    *,
    job_id: str,
    bucket: str,
    base_key: str,
    state: JobStateManager,
    minio: MinIOClient,
    config: WorkerConfig,
) -> dict[str, str]:
    """The starter code's C/C++ files: a ZIP (read like the submissions) or one file.

    Raises:
        ValueError: rejected, or no C/C++ source in it (the job is FAILED first).
    """
    try:
        if base_key.lower().endswith(".zip"):
            files = {
                entry.filename: entry.source_code
                for entry in minio.stream_source_files(
                    bucket, base_key,
                    max_file_bytes=config.max_file_bytes, limits=config.zip_limits,
                )
            }
        else:
            entry = minio.read_source(bucket, base_key, max_file_bytes=config.max_file_bytes)
            files = {entry.filename: entry.source_code}
    except ZipRejected as exc:
        _fail(state, job_id, f"Starter code rejected: {exc}")
        raise
    if not files:
        message = f"The starter code ZIP has no source files ({_SOURCE_KINDS})"
        _fail(state, job_id, message)
        raise ValueError(f"{message}: {bucket}/{base_key}")
    return files


def pair_event(job_id: str, flagged: FlaggedPair, rank: int = 0) -> SuspiciousPairEvent:
    """The SUSPICIOUS_PAIR event of a flagged pair; ``rank`` is its place, most similar first."""
    longest = sorted(flagged.matches, key=lambda m: m.a_end - m.a_start, reverse=True)
    kept = sorted(longest[:MAX_MATCHES_PER_PAIR], key=lambda m: (m.a_start, m.b_start))
    return SuspiciousPairEvent.create(
        job_id=job_id,
        file_a=flagged.a.name,
        file_b=flagged.b.name,
        score=flagged.similarity,
        fp_size_a=flagged.size_a,
        fp_size_b=flagged.size_b,
        containment=flagged.containment,
        shared=flagged.shared,
        files_a=flagged.a.files,
        files_b=flagged.b.files,
        lines_a=flagged.a.line_count,
        lines_b=flagged.b.line_count,
        matched_lines_a=flagged.matched_lines_a,
        matched_lines_b=flagged.matched_lines_b,
        matches=[m.as_event() for m in kept],
        rank=rank,
    )


def run_hash_stage(
    *,
    job_id: str,
    bucket: str,
    zip_key: str,
    threshold: float,
    state: JobStateManager,
    minio: MinIOClient,
    config: WorkerConfig,
    attempt: int = 1,
    base_key: str | None = None,
) -> HashStageResult:
    """Run extraction → grouping → fingerprinting → comparison for one job.

    *base_key* is the starter code (a ZIP or one source file in *bucket*):
    its fingerprints are removed from every submission.

    On return, the result summary is in MinIO, the document of every flagged
    submission is in the reports bucket, and the pair list + metadata are in
    Redis. The job is left in ``COMPARING``; the caller decides how to finish it.

    Raises:
        ValueError: unusable input (rejected ZIP or starter code, no C/C++
            files, fewer than 2 submissions or too many). The job status is
            set to ``FAILED`` before raising.
        Exception: infrastructure errors propagate (the caller marks FAILED).
    """
    t_start = time.perf_counter()
    params = config.params

    # ── Extract ──────────────────────────────────────────────────────
    state.update_status(
        job_id, JobStatus.EXTRACTING, progress=2,
        message="Streaming ZIP from MinIO" + (f" (attempt {attempt})" if attempt > 1 else ""),
    )

    files: dict[str, str] = {}
    zip_report = ZipReport()
    try:
        for entry in minio.stream_source_files(
            bucket, zip_key,
            max_file_bytes=config.max_file_bytes,
            limits=config.zip_limits,
            report=zip_report,
        ):
            files[entry.filename] = entry.source_code
    except ZipRejected as exc:
        _fail(state, job_id, f"ZIP rejected: {exc}")
        raise

    if not files:
        message = f"No source files ({_SOURCE_KINDS}) found in ZIP"
        if zip_report.skipped:
            message += f" ({len(zip_report.skipped)} skipped: {zip_report.skipped[0]})"
        _fail(state, job_id, message)
        raise ValueError(f"No source files in ZIP: {bucket}/{zip_key}")

    base_files = None
    if base_key:
        base_files = read_starter_code(
            job_id=job_id, bucket=bucket, base_key=base_key,
            state=state, minio=minio, config=config,
        )

    # ── Group into submissions, parse + fingerprint ──────────────────
    state.update_status(
        job_id, JobStatus.PARSING, progress=10,
        message=f"Parsing {len(files)} files",
    )
    submissions, parse_skipped, parsed = build_submissions(
        files, k=params.k, w=params.w, max_bytes=config.max_file_bytes,
    )
    skipped = zip_report.skipped + parse_skipped
    n = len(submissions)

    if n < 2:
        _fail(state, job_id, (
            f"Need at least 2 submissions to compare; found {n} ({parsed} files parsed, "
            f"{len(skipped)} skipped). Each top-level folder, ZIP or file in the upload is "
            "one submission."
        ))
        raise ValueError(f"Fewer than 2 submissions in {bucket}/{zip_key}")
    if n > config.max_submissions:
        _fail(state, job_id, (
            f"The ZIP holds {n} submissions; at most {config.max_submissions} can be "
            "compared in one job"
        ))
        raise ValueError(f"Too many submissions ({n}) in {bucket}/{zip_key}")

    hashing_message = f"{n} submissions ({parsed} files) fingerprinted, {len(skipped)} skipped"
    if zip_report.fallback_decoded:
        hashing_message += f", {len(zip_report.fallback_decoded)} read as Windows-1252"
    state.update_status(job_id, JobStatus.HASHING, progress=40, message=hashing_message)

    # ── Compare: filter, then score every pair exactly ───────────────
    total_possible = n * (n - 1) // 2
    state.update_status(
        job_id, JobStatus.COMPARING, progress=55,
        message=(
            f"Comparing all {total_possible} pairs of submissions"
            + (" (starter code removed)" if base_files else "")
        ),
    )
    analysis = compare_submissions(
        submissions, params=params, base_files=base_files, skipped=skipped, files_parsed=parsed,
    )
    flagged = flag_pairs(analysis, threshold)
    # flag_pairs returns the most similar first: that order is the pairs' rank
    pairs = [pair_event(job_id, f, rank) for rank, f in enumerate(flagged, 1)]

    # ── Persist ──────────────────────────────────────────────────────
    # Documents of flagged submissions go to the reports bucket for the
    # ai-worker and the side-by-side view.
    by_name = {sub.name: sub for sub in submissions}
    stored: set[str] = set()
    for p in pairs:
        for name, object_key in ((p.fileAName, p.fileAObjectKey), (p.fileBName, p.fileBObjectKey)):
            if name not in stored:
                minio.put_text(config.reports_bucket, object_key, by_name[name].document)
                stored.add(name)

    filters = analysis.filters
    elapsed = time.perf_counter() - t_start
    key = results_key(job_id)
    minio.put_json(bucket=bucket, object_key=key, data={
        "jobId":              job_id,
        "threshold":          threshold,
        "settings": {
            "k": params.k,
            "w": params.w,
            "commonCodeFraction": params.common_fraction,
            "commonCodeMinSubmissions": params.common_minimum,
            "minSharedFingerprints": params.min_shared,
        },
        "totalSubmissions":   n,
        "totalFiles":         parsed,
        "submissions": [
            {
                "name": sub.name,
                "files": sub.files,
                "tokens": sub.token_count,
                "fingerprints": len(analysis.sets[i]),
                "filesWithSyntaxErrors": sub.syntax_error_files,
            }
            for i, sub in enumerate(submissions)
        ],
        "skipped":            skipped,
        "decodedAsWindows1252": zip_report.fallback_decoded,
        "starterCode": None if base_files is None else {
            "files": sorted(base_files),
            "fingerprints": filters.base_fingerprints,
        },
        "commonCode": {
            "maxSubmissions": filters.common_limit,
            "fingerprints": filters.common_fingerprints,
        },
        "suspiciousPairs":    [dataclasses.asdict(p) for p in pairs],
        "comparedPairs":      len(analysis.scores),
        "totalPossiblePairs": total_possible,
        "elapsedSeconds":     round(elapsed, 3),
        "completedAt":        datetime.now(timezone.utc).isoformat(),
    })

    state.store_pairs(job_id, [dataclasses.asdict(p) for p in pairs])

    logger.info(
        "[handler] Hash stage done | jobId=%s | submissions=%d | files=%d | skipped=%d | "
        "starter=%s | common=%d | pairs=%d | threshold=%.2f | elapsed=%.3fs",
        job_id, n, parsed, len(skipped),
        "no" if filters.base_fingerprints is None else filters.base_fingerprints,
        filters.common_fingerprints, len(pairs), threshold, elapsed,
    )

    return HashStageResult(
        job_id=job_id,
        pairs=pairs,
        submissions=n,
        files_parsed=parsed,
        skipped=skipped,
        fallback_decoded=zip_report.fallback_decoded,
        compared_pairs=len(analysis.scores),
        total_possible_pairs=total_possible,
        base_fingerprints=filters.base_fingerprints,
        common_fingerprints=filters.common_fingerprints,
        elapsed_seconds=elapsed,
        result_key=key,
    )


def mark_complete_without_ai(state: JobStateManager, result: HashStageResult) -> None:
    """Finish a job that will not go through AI analysis."""
    if result.pairs:
        message = (
            f"Complete: {len(result.pairs)} suspicious pairs among {result.submissions} submissions"
        )
    else:
        message = (
            f"Complete: no suspicious pairs among {result.submissions} submissions "
            f"({result.files_parsed} files)"
        )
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
        baseCodeKey          str   optional: starter code in the same bucket, a ZIP
                                   (``.zip``) or one source file

    Error handling:
        - ``ValueError`` (bad payload, unusable ZIP) → re-raised; the Kafka
          client routes it to the DLQ without retrying.
        - Anything else → job marked FAILED, then re-raised for retry.

    Redelivery (the worker died before committing the offset):
        - A job whose hand-off already finished is skipped.
        - Otherwise the stage runs again from the start. Pair IDs are
          deterministic, so pairs that were already produced are produced again
          with the same IDs, and the ai-worker counts each pair once.
        - After ``config.max_job_attempts`` attempts the job is FAILED and
          dead-lettered instead of being retried forever.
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
    base_key = payload.get("baseCodeKey")
    if base_key is not None and not isinstance(base_key, str):
        raise ValueError("Payload field baseCodeKey must be a string")

    if state.is_handed_off(job_id):
        logger.info(
            "[handler] Skipping redelivered JOB_CREATED | jobId=%s | hand-off already done",
            job_id,
        )
        return

    attempt = state.start_attempt(job_id)
    if attempt > config.max_job_attempts:
        message = (
            f"Gave up after {config.max_job_attempts} attempts: the hash worker failed "
            "or restarted every time it processed this job"
        )
        state.update_status(job_id, JobStatus.FAILED, progress=0, message=message)
        raise ValueError(message)

    logger.info(
        "[handler] Processing JOB_CREATED | jobId=%s | key=%s/%s | starter=%s | "
        "threshold=%.2f | attempt=%d",
        job_id, bucket, zip_key, base_key or "-", threshold, attempt,
    )

    try:
        result = run_hash_stage(
            job_id=job_id, bucket=bucket, zip_key=zip_key, threshold=threshold,
            state=state, minio=minio, config=config, attempt=attempt,
            base_key=base_key or None,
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
        state.mark_handed_off(job_id)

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
