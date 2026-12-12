"""Codeguard AI worker — consumes suspicious pairs and writes forensic reports.

Usage:
    python main.py --kafka

Pipeline per job batch (see handler.py):
    suspicious-pairs topic → group similar pairs → LLM analysis of each group's
    most similar pair → reports to MinIO (reports/{jobId}/{pairId}.json)
    → per-pair verdict in Redis → job COMPLETE once every pair has a report.

LLM configuration (any OpenAI-compatible chat-completions API):
    LLM_API_KEY     API key (falls back to OPENAI_API_KEY). Without a key the
                    worker still runs and stores INCONCLUSIVE fallback reports.
    LLM_API_URL     Base URL, e.g. https://api.openai.com/v1 or
                    https://api.groq.com/openai/v1 (falls back to OPENAI_BASE_URL)
    LLM_MODEL       Model name (falls back to OPENAI_MODEL; default gpt-4o-mini)
    LLM_REVIEW_SIMILARITY
                    Pairs at least this similar (default 0.9) that the AI does
                    not call plagiarism are flagged for human review.
    LLM_MAX_PAIRS_PER_JOB
                    LLM calls per job (default 50): the most similar pairs get
                    an AI verdict each, the rest are flagged for human review.
                    0: no limit.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

if TYPE_CHECKING:
    from forensic_analyst import ForensicAnalyst

logger = logging.getLogger("codeguard.ai-worker")

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _env(*names: str, default: str = "") -> str:
    """First non-empty value among the given environment variables."""
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def llm_base_url() -> str | None:
    """Base URL for the OpenAI client.

    Accepts a full ``.../chat/completions`` URL too (older configs used one).
    """
    url = _env("LLM_API_URL", "OPENAI_BASE_URL")
    if not url:
        return None
    url = url.rstrip("/")
    suffix = "/chat/completions"
    if url.endswith(suffix):
        url = url[: -len(suffix)]
    return url


def build_analyst() -> ForensicAnalyst:
    from openai import AsyncOpenAI

    from forensic_analyst import ForensicAnalyst
    from rate_limiter import TokenBucket, TokenBucketConfig

    api_key = _env("LLM_API_KEY", "OPENAI_API_KEY")
    if api_key in ("insert_your_actual_api_key_here", "changeme"):
        api_key = ""
    model = _env("LLM_MODEL", "OPENAI_MODEL", default="gpt-4o-mini")
    max_concurrent = int(_env("LLM_MAX_CONCURRENT", default="5"))
    requests_per_second = float(_env("LLM_REQUESTS_PER_SECOND", default="5"))

    client = None
    if api_key:
        # Retries are handled by ForensicAnalyst (with backoff), not the SDK.
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=llm_base_url(),
            max_retries=0,
            timeout=float(_env("LLM_TIMEOUT_SECONDS", default="60")),
        )
        logger.info("LLM configured | model=%s | base_url=%s", model, llm_base_url() or "default")
    else:
        logger.warning(
            "No LLM_API_KEY / OPENAI_API_KEY set — reports will be INCONCLUSIVE fallbacks. "
            "Set a key to enable AI analysis."
        )

    return ForensicAnalyst(
        openai_client=client,
        rate_limiter=TokenBucket(TokenBucketConfig(
            rate=requests_per_second, capacity=float(max_concurrent),
        )),
        semaphore=asyncio.Semaphore(max_concurrent),
        model=model,
        temperature=float(_env("LLM_TEMPERATURE", default="0.2")),
        max_tokens=int(_env("LLM_MAX_TOKENS", default="1000")),
        max_source_chars=int(_env("LLM_MAX_SOURCE_CHARS", default="4000")),
    )


def run_kafka_worker() -> int:
    from handler import AIWorkerConfig, handle_pair_batch
    from kafka_client import run_consumer_loop
    from report_store import (
        BUCKET_REPORTS,
        ReportStore,
        ensure_report_bucket,
        get_redis,
        mark_job_failed,
    )

    # Health checks — exit non-zero so the container restarts if infra is down
    try:
        get_redis().ping()
    except Exception as e:
        logger.error("Redis is unreachable — aborting: %s", e)
        return 1
    try:
        ensure_report_bucket()
    except Exception as e:
        logger.error("MinIO is unreachable — aborting: %s", e)
        return 1

    analyst = build_analyst()
    sink = ReportStore()
    config = AIWorkerConfig(
        max_source_chars=analyst.max_source_chars,
        report_source_chars=int(_env("REPORT_SOURCE_CHARS", default="20000")),
        reports_bucket=BUCKET_REPORTS,
        review_similarity=float(_env("LLM_REVIEW_SIMILARITY", default="0.9")),
        max_pairs_per_job=int(_env("LLM_MAX_PAIRS_PER_JOB", default="50")),
    )

    async def handler(payloads: list[dict]) -> None:
        await handle_pair_batch(payloads, analyst=analyst, sink=sink, config=config)

    def give_up(job_id: str, reason: str) -> None:
        # The batch went to the dead-letter topic: fail the job rather than
        # leave it in AI_ANALYSIS forever.
        if mark_job_failed(job_id, f"AI analysis failed: {reason[:300]}"):
            logger.error("[ai-worker] job=%s marked FAILED", job_id)

    logger.info("[ai-worker] listening on suspicious-pairs topic")
    run_consumer_loop(handler, on_give_up=give_up)
    return 0


def main(argv: list[str]) -> int:
    load_dotenv(_REPO_ROOT / ".env")  # no-op in Docker
    logging.basicConfig(
        level=getattr(logging, _env("LOG_LEVEL", default="INFO").upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    if "--kafka" not in argv:
        print("Usage: python main.py --kafka", file=sys.stderr)
        return 2
    return run_kafka_worker()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
