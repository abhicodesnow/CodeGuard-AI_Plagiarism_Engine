"""Codeguard Hash Worker — Phase 2 + Phase 3 entry point.

Usage:
    python main.py --zip <bucket>/<object_key> --job-id <uuid> [--base <key>]   # Phase 2 mode
    python main.py --kafka                                                     # Phase 3 mode

Phase 2 (--zip):
    Reads a ZIP from MinIO, groups its C/C++ files into submissions,
    fingerprints them (tree-sitter tokens, winnowing), removes the starter
    code (--base) and common code, scores every pair of submissions, writes
    results to MinIO and job status to Redis, and marks the job COMPLETE (no
    AI stage).

Phase 3 (--kafka):
    Consumes JOB_CREATED events from the Kafka 'submissions' topic and runs
    the same pipeline (handler.run_hash_stage). Flagged pairs are produced to
    'suspicious-pairs' and the job is left in AI_ANALYSIS for the ai-worker,
    which sets COMPLETE. Failures are routed to the DLQ.

State transitions published to Redis throughout:
    PENDING → EXTRACTING → PARSING → HASHING → COMPARING
            → AI_ANALYSIS (Kafka mode, ≥1 pair) or COMPLETE (or FAILED)
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import os
import signal
import sys
from pathlib import Path
from types import FrameType

from dotenv import load_dotenv

# handler also makes shared/schemas.py importable (see _ensure_shared_on_path)
from handler import WorkerConfig, mark_complete_without_ai, run_hash_stage
from minio_client import MinIOClient
from schemas import SuspiciousPairEvent
from state import JobStateManager, JobStatus

# Load .env from repo root (two levels up from services/hash-worker/).
# In the Docker image there is no .env and this is a no-op.
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(_REPO_ROOT / ".env")

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
logger = logging.getLogger("codeguard.hash-worker")


def _build_minio_client() -> MinIOClient:
    """Construct MinIOClient from environment variables."""
    endpoint = os.getenv("MINIO_ENDPOINT", "localhost")
    port = os.getenv("MINIO_PORT", "9000")
    # If endpoint already contains a port, use as-is
    full_endpoint = endpoint if ":" in endpoint else f"{endpoint}:{port}"

    access_key = os.getenv(
        "MINIO_ROOT_USER", os.getenv("MINIO_ACCESS_KEY", "codeguard"),
    )
    secret_key = os.getenv(
        "MINIO_ROOT_PASSWORD",
        os.getenv("MINIO_SECRET_KEY", "codeguard-secret-change-in-prod"),
    )
    secure = os.getenv("MINIO_USE_SSL", "false").lower() == "true"

    return MinIOClient(
        endpoint=full_endpoint,
        access_key=access_key,
        secret_key=secret_key,
        secure=secure,
    )


def _build_state_manager() -> JobStateManager:
    """Construct JobStateManager from environment variables."""
    redis_url = os.getenv("REDIS_URL")
    if redis_url is None:
        host = os.getenv("REDIS_HOST", "localhost")
        port = os.getenv("REDIS_PORT", "6379")
        redis_url = f"redis://{host}:{port}"
    return JobStateManager(redis_url=redis_url)


class PipelineError(Exception):
    """Raised for unrecoverable errors that should fail the entire job."""
    pass


def run_pipeline(
    job_id: str,
    bucket: str,
    object_key: str,
    threshold: float | None = None,
    max_file_bytes: int = 500_000,
    minio: MinIOClient | None = None,
    state: JobStateManager | None = None,
    base_key: str | None = None,
) -> list[SuspiciousPairEvent]:
    """Run the hash stage for one ZIP without Kafka (CLI mode).

    Uses the same pipeline as the Kafka handler (:func:`handler.run_hash_stage`)
    but finishes the job as ``COMPLETE`` itself, since no ai-worker is involved.

    State transitions published to Redis throughout:
      PENDING → EXTRACTING → PARSING → HASHING → COMPARING → COMPLETE (or FAILED)

    *base_key* is the starter code, in the same bucket: a ZIP or one source file.

    Returns the flagged pairs, highest similarity first.
    Raises PipelineError on any failure (the job is marked FAILED first).
    """
    if minio is None:
        minio = _build_minio_client()
    if state is None:
        state = _build_state_manager()

    # Env defaults (detection settings, ZIP limits, ...) with this run's arguments on top
    config = WorkerConfig.from_env()
    if threshold is None:
        threshold = config.threshold
    config = dataclasses.replace(
        config, bucket=bucket, threshold=threshold, max_file_bytes=max_file_bytes,
    )

    logger.info(
        "Pipeline starting | job=%s | bucket=%s | key=%s | threshold=%.2f",
        job_id, bucket, object_key, threshold,
    )
    state.update_status(job_id, JobStatus.PENDING, 0, "Job received")

    try:
        minio.ensure_bucket(config.reports_bucket)
        result = run_hash_stage(
            job_id=job_id, bucket=bucket, zip_key=object_key, threshold=threshold,
            state=state, minio=minio, config=config, base_key=base_key,
        )
    except ValueError as e:
        # Unusable input — run_hash_stage already marked the job FAILED.
        logger.error("Pipeline failed | job=%s | %s", job_id, e)
        raise PipelineError(str(e)) from e
    except Exception as e:
        logger.exception("Pipeline error | job=%s", job_id)
        state.update_status(
            job_id, JobStatus.FAILED, 0, f"Pipeline error: {type(e).__name__}: {e}",
        )
        raise PipelineError(f"{type(e).__name__}: {e}") from e

    mark_complete_without_ai(state, result)
    for pair in result.pairs:
        logger.info(
            "SUSPICIOUS  %s <-> %s  similarity=%.4f  containment=%.4f",
            pair.fileAName, pair.fileBName, pair.similarityScore, pair.containmentScore,
        )
    return result.pairs


# ── Kafka mode (Phase 3) ─────────────────────────────────────────────────────

# Global shutdown flag for SIGTERM handling
_shutdown = False


def _handle_sigterm(sig: int, frame: FrameType | None) -> None:
    """SIGTERM handler — sets shutdown flag for graceful drain."""
    global _shutdown
    _shutdown = True
    logging.info("[hash-worker] SIGTERM received — draining in-flight messages")


def run_kafka_worker() -> int:
    """Start the hash-worker in Kafka consumer mode.

    1. Load config from env
    2. Health check Kafka + MinIO + Redis — exit code 1 if any unreachable
    3. Register SIGTERM handler → sets a shutdown flag
    4. Build KafkaConfig, MinIOClient, JobStateManager
    5. Instantiate HashWorkerKafkaClient
    6. Start consuming
    """
    from handler import handle_job_created
    from kafka_client import HashWorkerKafkaClient, KafkaConfig

    # Register SIGTERM handler
    signal.signal(signal.SIGTERM, _handle_sigterm)

    # Load config
    broker = os.getenv("KAFKA_BROKERS", "localhost:9092")
    kafka_config = KafkaConfig(
        broker=broker,
        consumer_group="hash-workers",
        input_topic=os.getenv("KAFKA_INPUT_TOPIC", "submissions"),
        suspicious_pairs_topic=os.getenv(
            "KAFKA_SUSPICIOUS_PAIRS_TOPIC", "suspicious-pairs",
        ),
        results_topic=os.getenv("KAFKA_RESULTS_TOPIC", "forensic-results"),
        dlq_topic=os.getenv("KAFKA_DLQ_TOPIC", "dead-letter"),
        max_poll_interval_ms=int(os.getenv("KAFKA_MAX_POLL_INTERVAL_MS", "3600000")),
    )

    worker_config = WorkerConfig.from_env()
    minio_client = _build_minio_client()
    state_mgr = _build_state_manager()

    # Health checks
    if not minio_client.health_check():
        logger.error("MinIO is unreachable — aborting Kafka mode")
        return 1
    if not state_mgr.health_check():
        logger.error("Redis is unreachable — aborting Kafka mode")
        return 1
    minio_client.ensure_bucket(worker_config.reports_bucket)

    # Build Kafka client (also validates broker connectivity)
    try:
        client = HashWorkerKafkaClient(kafka_config)
    except Exception as e:
        logger.error("Failed to connect to Kafka broker: %s", e)
        return 1

    if not client.health_check():
        logger.warning(
            "Kafka health check returned False — broker may not be fully ready, "
            "but continuing (consumer will retry on poll)"
        )

    logger.info(
        "[hash-worker] Kafka mode — listening on '%s' topic",
        kafka_config.input_topic,
    )

    # Wire the shutdown flag into the client
    def _check_shutdown() -> None:
        if _shutdown:
            client.shutdown = True

    # Start consuming
    try:
        # Periodic shutdown check — we hook into the client's poll loop
        # by setting the shutdown flag on the client instance
        import threading

        def _shutdown_watcher() -> None:
            """Background thread that propagates SIGTERM to the client."""
            while not _shutdown:
                import time as _time
                _time.sleep(0.5)
            client.shutdown = True

        watcher = threading.Thread(target=_shutdown_watcher, daemon=True)
        watcher.start()

        client.start(
            handler=lambda payload: handle_job_created(
                payload,
                kafka=client,
                state=state_mgr,
                minio=minio_client,
                config=worker_config,
            )
        )
    except KeyboardInterrupt:
        logger.info("[hash-worker] KeyboardInterrupt — shutting down")
    finally:
        client.close()

    logger.info("[hash-worker] Shutdown complete")
    return 0


# ── CLI entry point ──────────────────────────────────────────────────────────


def main() -> int:
    """CLI entry point for the Codeguard plagiarism-detection pipeline."""
    parser = argparse.ArgumentParser(
        description="Codeguard Hash Worker — standalone pipeline runner",
    )

    # Mode selection — mutually exclusive
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--kafka", action="store_true",
        help="Start in Kafka consumer mode (Phase 3)",
    )
    mode_group.add_argument(
        "--zip",
        help="<bucket>/<object_key> path to the ZIP in MinIO (Phase 2)",
    )

    parser.add_argument(
        "--job-id",
        help="Unique job identifier (UUID) — required with --zip",
    )
    parser.add_argument(
        "--base",
        help="key of the starter code in the same bucket (a ZIP or one source file)",
    )
    parser.add_argument(
        "--threshold", type=float,
        default=None,
        help="similarity threshold (default: env SUSPICIOUS_PAIR_THRESHOLD or 0.40)",
    )
    parser.add_argument(
        "--output", choices=["json", "table"],
        default="table",
        help="Output format (default: table)",
    )
    args = parser.parse_args()

    # ── Kafka mode ────────────────────────────────────────────────────────
    if args.kafka:
        return run_kafka_worker()

    # ── ZIP mode (Phase 2 — unchanged) ────────────────────────────────────
    if not args.job_id:
        print("ERROR: --job-id is required when using --zip mode", file=sys.stderr)
        return 1

    # Parse bucket / key
    zip_path: str = args.zip
    if "/" not in zip_path:
        print(f"ERROR: --zip must be <bucket>/<key>, got: {zip_path}", file=sys.stderr)
        return 1
    bucket, object_key = zip_path.split("/", 1)
    job_id: str = args.job_id

    # Config from environment (run_pipeline applies the threshold's default)
    max_file_bytes = int(os.getenv("MAX_FILE_BYTES", "500000"))

    # Build clients
    minio = _build_minio_client()
    state = _build_state_manager()

    # Health checks
    if not minio.health_check():
        print("ERROR: MinIO is unreachable", file=sys.stderr)
        return 1
    if not state.health_check():
        print("ERROR: Redis is unreachable", file=sys.stderr)
        return 1
    logger.info("Health checks passed — MinIO and Redis are reachable")

    try:
        pairs = run_pipeline(
            job_id=job_id,
            bucket=bucket,
            object_key=object_key,
            threshold=args.threshold,
            max_file_bytes=max_file_bytes,
            minio=minio,
            state=state,
            base_key=args.base,
        )

        if args.output == "json":
            output = [dataclasses.asdict(p) for p in pairs]
            print(json.dumps(output, indent=2))
        else:
            # Table output
            print(f"\n{'=' * 70}")
            print(f"  Codeguard Pipeline — Job {job_id}")
            print(f"{'=' * 70}")
            if not pairs:
                print("  No suspicious pairs found.")
            else:
                print(f"\n{'Sim.':>5}  {'Cont.':>5}  {'Submission A':<27}  {'Submission B':<27}")
                print("-" * 70)
                for p in sorted(pairs, key=lambda x: x.similarityScore, reverse=True):
                    print(f"{p.similarityScore:>5.2f}  {p.containmentScore:>5.2f}  "
                          f"{p.fileAName:<27}  {p.fileBName:<27}")
            print(f"{'=' * 70}\n")

        return 0

    except PipelineError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
