"""Batch handler for SUSPICIOUS_PAIR events.

The Kafka consumer (kafka_client.run_consumer_loop) collects the pairs of one
job into a batch and calls :func:`handle_pair_batch` with them. For each job:

1. Parse the events (shared contract: shared/schemas.py) and drop duplicates.
2. Group pairs into similarity groups ("cheating rings") with the deduplicator.
   Only the most similar pair of each group goes to the LLM.
3. For each group: fetch both sources from MinIO, analyse the representative
   pair, store its report, then store an inherited report for every other pair
   of the group (no extra LLM call).
4. Mark the group's pairs done. Once every pair of the job has a report, the
   job becomes COMPLETE (report_store.mark_pairs_done).

Groups are processed concurrently; ForensicAnalyst's semaphore and rate
limiter bound the number of LLM calls in flight.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


def _ensure_shared_on_path() -> None:
    """Make ``shared/schemas.py`` importable (copied next to this file in Docker)."""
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

from deduplicator import build_synthetic_report, deduplicate_pairs  # noqa: E402
from forensic_analyst import ForensicAnalyst, ForensicReport, PairInput  # noqa: E402
from kafka_client import PermanentFailure  # noqa: E402
from schemas import SuspiciousPairEvent  # noqa: E402

logger = logging.getLogger("codeguard.ai-handler")


@dataclass
class AIWorkerConfig:
    # Characters of each file sent to the LLM (keeps prompts within budget).
    max_source_chars: int = 4000
    # Characters of each file stored in the report for the side-by-side view.
    report_source_chars: int = 20_000
    # Bucket holding extracted/{jobId}/{file} sources (uploaded by the hash-worker).
    reports_bucket: str = "codeguard-reports"


class ReportSink(Protocol):
    """Storage the handler needs (report_store.ReportStore in production)."""

    def fetch_source(self, bucket: str, object_key: str) -> str | None: ...

    def store_report(self, job_id: str, pair_id: str, report: dict[str, Any]) -> str: ...

    def mark_pairs_done(self, job_id: str, pair_ids: list[str]) -> tuple[str, int, int]: ...


def truncate_source(source: str, max_chars: int) -> str:
    """Cut *source* to at most *max_chars*, at a line boundary when possible."""
    if len(source) <= max_chars:
        return source
    cut = source[:max_chars]
    last_newline = cut.rfind("\n")
    if last_newline > 0:
        cut = cut[:last_newline]
    return cut + "\n... [truncated]"


def build_report_document(
    event: SuspiciousPairEvent,
    report: ForensicReport,
    source_a: str,
    source_b: str,
    *,
    model: str | None,
    group_size: int,
    config: AIWorkerConfig,
) -> dict[str, Any]:
    """The JSON stored at reports/{jobId}/{pairId}.json for an analysed pair.

    Matches ForensicReport in shared/types/index.ts (read by the web app).
    """
    return {
        "schemaVersion":          1,
        "pairId":                 event.pairId,
        "jobId":                  event.jobId,
        "fileAName":              event.fileAName,
        "fileBName":              event.fileBName,
        "similarityScore":        event.similarityScore,
        "verdict":                report.verdict,
        "confidence":             report.confidence,
        "obfuscation_techniques": list(report.obfuscation_techniques),
        "evidence_summary":       report.evidence_summary,
        "is_fallback":            report.is_fallback,
        "raw_llm_response":       report.raw_llm_response,
        "file_a_diff":            truncate_source(source_a, config.report_source_chars),
        "file_b_diff":            truncate_source(source_b, config.report_source_chars),
        "isRepresentative":       True,
        "representativePairId":   event.pairId,
        "groupSize":              group_size,
        "model":                  None if report.is_fallback else model,
        "generatedAt":            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _parse_batch(
    payloads: list[dict[str, Any]],
) -> tuple[dict[str, list[SuspiciousPairEvent]], list[tuple[str, str, str]]]:
    """Split a batch into valid events per job and malformed (job, pair, error) entries."""
    by_job: dict[str, dict[str, SuspiciousPairEvent]] = defaultdict(dict)
    malformed: list[tuple[str, str, str]] = []
    for payload in payloads:
        try:
            event = SuspiciousPairEvent.from_payload(payload)
        except ValueError as exc:
            job_id, pair_id = payload.get("jobId"), payload.get("pairId")
            if job_id and pair_id:
                malformed.append((str(job_id), str(pair_id), str(exc)))
            else:
                logger.error("Dropping unidentifiable pair event: %s | payload=%r", exc, payload)
            continue
        by_job[event.jobId].setdefault(event.pairId, event)  # drop redelivered duplicates
    return {job: list(events.values()) for job, events in by_job.items()}, malformed


async def handle_pair_batch(
    payloads: list[dict[str, Any]],
    *,
    analyst: ForensicAnalyst,
    sink: ReportSink,
    config: AIWorkerConfig,
) -> None:
    """Analyse and store reports for one batch of SUSPICIOUS_PAIR payloads.

    Raises:
        PermanentFailure: nothing in the batch could be identified (→ DLQ).
        Exception: storage errors propagate so the consumer retries the batch.
    """
    by_job, malformed = _parse_batch(payloads)
    if not by_job and not malformed:
        raise PermanentFailure(f"Batch of {len(payloads)} contained no usable pair events")

    # A malformed event still needs a report and a "done" mark, otherwise its
    # job would wait in AI_ANALYSIS forever.
    for job_id, pair_id, error in malformed:
        logger.error("Malformed pair event | job=%s | pair=%s | %s", job_id, pair_id, error)
        fallback = analyst.fallback_report(pair_id, f"the pair event was malformed ({error})")
        doc = {
            "schemaVersion": 1, "pairId": pair_id, "jobId": job_id,
            **dataclasses.asdict(fallback),
            "isRepresentative": True, "representativePairId": pair_id, "groupSize": 2,
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        doc.pop("pair_id", None)
        await asyncio.to_thread(sink.store_report, job_id, pair_id, doc)
        await asyncio.to_thread(sink.mark_pairs_done, job_id, [pair_id])

    for job_id, events in by_job.items():
        await _process_job(job_id, events, analyst=analyst, sink=sink, config=config)


async def _process_job(
    job_id: str,
    events: list[SuspiciousPairEvent],
    *,
    analyst: ForensicAnalyst,
    sink: ReportSink,
    config: AIWorkerConfig,
) -> None:
    by_id = {e.pairId: e for e in events}
    dedup = deduplicate_pairs([dataclasses.asdict(e) for e in events])

    groups: dict[str, list[str]] = defaultdict(list)   # representative → member pair IDs
    for pair_id, rep_id in dedup.ring_map.items():
        groups[rep_id].append(pair_id)

    logger.info(
        "Analysing job=%s | pairs=%d | groups=%d (LLM calls)",
        job_id, len(events), len(groups),
    )

    # Each source is fetched once per batch, even if it appears in many pairs.
    source_tasks: dict[str, asyncio.Task[str | None]] = {}

    async def get_source(object_key: str) -> str | None:
        if object_key not in source_tasks:
            source_tasks[object_key] = asyncio.create_task(
                asyncio.to_thread(sink.fetch_source, config.reports_bucket, object_key)
            )
        return await source_tasks[object_key]

    async def process_group(rep_id: str) -> None:
        rep = by_id[rep_id]
        member_ids = groups[rep_id]
        group_files = {
            name for pid in member_ids for name in (by_id[pid].fileAName, by_id[pid].fileBName)
        }

        source_a, source_b = await asyncio.gather(
            get_source(rep.fileAObjectKey), get_source(rep.fileBObjectKey),
        )
        missing = [
            name for name, src in ((rep.fileAName, source_a), (rep.fileBName, source_b))
            if not src
        ]
        if missing:
            report = analyst.fallback_report(
                rep_id, f"source code could not be loaded for {', '.join(missing)}",
            )
        else:
            report = await analyst.analyse(PairInput(
                pair_id=rep_id,
                file_a=rep.fileAName,
                file_b=rep.fileBName,
                source_a=truncate_source(source_a or "", config.max_source_chars),
                source_b=truncate_source(source_b or "", config.max_source_chars),
                similarity=rep.similarityScore,
            ))

        rep_doc = build_report_document(
            rep, report, source_a or "", source_b or "",
            model=analyst.model, group_size=len(group_files), config=config,
        )
        await asyncio.to_thread(sink.store_report, job_id, rep_id, rep_doc)

        for pair_id in member_ids:
            if pair_id == rep_id:
                continue
            member = by_id[pair_id]
            doc = build_synthetic_report(dataclasses.asdict(member), rep_doc, len(group_files))
            src_a, src_b = await asyncio.gather(
                get_source(member.fileAObjectKey), get_source(member.fileBObjectKey),
            )
            doc["file_a_diff"] = truncate_source(src_a or "", config.report_source_chars)
            doc["file_b_diff"] = truncate_source(src_b or "", config.report_source_chars)
            await asyncio.to_thread(sink.store_report, job_id, pair_id, doc)

        status, done, total = await asyncio.to_thread(sink.mark_pairs_done, job_id, member_ids)
        logger.info(
            "[ai-worker] %s → %s (%.2f)%s | job=%s %s %d/%d",
            rep_id, report.verdict, report.confidence,
            f" +{len(member_ids) - 1} inherited" if len(member_ids) > 1 else "",
            job_id, status, done, total,
        )

    # Let every group finish before surfacing an error, so a retry of the batch
    # never races with groups still running from this attempt.
    results = await asyncio.gather(
        *(process_group(rep_id) for rep_id in groups), return_exceptions=True,
    )
    errors = [r for r in results if isinstance(r, BaseException)]
    if errors:
        logger.error("job=%s: %d of %d groups failed", job_id, len(errors), len(groups))
        raise errors[0]
