"""Batch handler for SUSPICIOUS_PAIR events.

The Kafka consumer (kafka_client.run_consumer_loop) collects the pairs of one
job into a batch and calls :func:`handle_pair_batch` with them. For each job:

1. Parse the events (shared contract: shared/schemas.py) and drop duplicates.
   Pairs that already have a report (redelivered after a restart) are only
   marked done again, never re-analysed.
2. Group pairs into similarity groups ("cheating rings") with the deduplicator.
   Only the most similar pair of each group goes to the LLM.
3. For each group: fetch both submissions' documents from MinIO, analyse the
   representative pair (a long document is cut down to the passages the
   hash-worker matched), store its report, then store an inherited report for
   every other pair of the group (no extra LLM call).
4. Flag pairs a person should check (review.py): very similar pairs the AI
   did not call plagiarism, and files that look like they address the AI.
5. Mark the group's pairs done. Once every pair of the job has a report, the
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
from review import review_reasons  # noqa: E402
from schemas import SuspiciousPairEvent  # noqa: E402

logger = logging.getLogger("codeguard.ai-handler")

# Schema 2: pairs of submissions, with the hash-worker's matching passages.
REPORT_SCHEMA_VERSION = 2


@dataclass
class AIWorkerConfig:
    # Characters of each submission sent to the LLM (keeps prompts within budget).
    max_source_chars: int = 4000
    # Characters of each submission stored in the report for the side-by-side view.
    report_source_chars: int = 100_000
    # Bucket holding extracted/{jobId}/{submission} documents (uploaded by the hash-worker).
    reports_bucket: str = "codeguard-reports"
    # A pair at least this similar that the AI does not call plagiarism is
    # flagged for human review (review.py).
    review_similarity: float = 0.9


class ReportSink(Protocol):
    """Storage the handler needs (report_store.ReportStore in production)."""

    def fetch_source(self, bucket: str, object_key: str) -> str | None: ...

    def store_report(self, job_id: str, pair_id: str, report: dict[str, Any]) -> str: ...

    def mark_pairs_done(self, job_id: str, pair_ids: list[str]) -> tuple[str, int, int]: ...

    def done_pairs(self, job_id: str) -> set[str]: ...


def truncate_source(source: str, max_chars: int) -> str:
    """Cut *source* to at most *max_chars*, at a line boundary when possible."""
    if len(source) <= max_chars:
        return source
    cut = source[:max_chars]
    last_newline = cut.rfind("\n")
    if last_newline > 0:
        cut = cut[:last_newline]
    return cut + "\n... [truncated]"


def excerpt_source(
    source: str,
    ranges: list[tuple[int, int]],
    max_chars: int,
    *,
    context: int = 2,
) -> str:
    """What the LLM sees of a submission: at most about *max_chars* characters.

    The whole source when it fits. Otherwise the matching passages (*ranges*:
    1-based, inclusive line ranges) with *context* lines around each, longest
    first while they fit, shown in file order with every stretch left out
    marked by a comment. Without ranges, the start of the source.
    """
    if len(source) <= max_chars or not ranges:
        return truncate_source(source, max_chars)

    lines = source.split("\n")
    n = len(lines)
    spans = sorted(
        (max(1, a - context), min(n, b + context)) for a, b in ranges if 1 <= a <= n and a <= b
    )
    merged: list[tuple[int, int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))

    def size(a: int, b: int) -> int:
        return sum(len(lines[i]) + 1 for i in range(a - 1, b)) + 48   # + an omission marker

    chosen: list[tuple[int, int]] = []
    used = 0
    for a, b in sorted(merged, key=lambda r: r[1] - r[0], reverse=True):
        if used + size(a, b) <= max_chars:
            chosen.append((a, b))
            used += size(a, b)
        elif not chosen:                    # the longest passage alone is too long: its start
            end = a
            while end < b and size(a, end + 1) <= max_chars:
                end += 1
            chosen.append((a, end))
            used += size(a, end)
    if not chosen:
        return truncate_source(source, max_chars)

    out: list[str] = []
    shown_to = 0
    for a, b in sorted(chosen):
        if a > shown_to + 1:
            out.append(f"// ... lines {shown_to + 1}-{a - 1} not shown ...")
        out.extend(lines[a - 1:b])
        shown_to = b
    if shown_to < n:
        out.append(f"// ... lines {shown_to + 1}-{n} not shown ...")
    return "\n".join(out)


def pair_details(event: SuspiciousPairEvent) -> dict[str, Any]:
    """The hash-worker's findings for a pair, as the report document stores them."""
    return {
        "containmentScore":   event.containmentScore,
        "sharedFingerprints": event.sharedFingerprints,
        "filesA":             list(event.filesA),
        "filesB":             list(event.filesB),
        "linesA":             event.linesA,
        "linesB":             event.linesB,
        "matchedLinesA":      event.matchedLinesA,
        "matchedLinesB":      event.matchedLinesB,
        "matches":            [dict(m) for m in event.matches],
    }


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
        "schemaVersion":          REPORT_SCHEMA_VERSION,
        "pairId":                 event.pairId,
        "jobId":                  event.jobId,
        "fileAName":              event.fileAName,
        "fileBName":              event.fileBName,
        "similarityScore":        event.similarityScore,
        **pair_details(event),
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
        "needs_review":           False,
        "review_reasons":         [],
    }


def flag_for_review(
    doc: dict[str, Any],
    sources: dict[str, str],
    config: AIWorkerConfig,
    *,
    inherited_from: dict[str, Any] | None = None,
) -> None:
    """Set ``needs_review`` / ``review_reasons`` on a report document.

    ``inherited_from`` is the representative's document when *doc* inherits
    its verdict: if that pair was flagged for its code, so is this one.
    """
    reasons = review_reasons(
        verdict=str(doc.get("verdict", "")),
        is_fallback=bool(doc.get("is_fallback")),
        similarity=float(doc.get("similarityScore") or 0.0),
        sources=sources,
        review_similarity=config.review_similarity,
    )
    if inherited_from is not None and any(
        "prompt injection" in r for r in inherited_from.get("review_reasons", [])
    ):
        reasons.append(
            "The verdict is inherited from "
            f"{inherited_from.get('fileAName')} \u2194 {inherited_from.get('fileBName')}, "
            "whose code looks like it addresses the AI reviewer."
        )
    doc["needs_review"] = bool(reasons)
    doc["review_reasons"] = reasons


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
            "schemaVersion": REPORT_SCHEMA_VERSION, "pairId": pair_id, "jobId": job_id,
            **dataclasses.asdict(fallback),
            "isRepresentative": True, "representativePairId": pair_id, "groupSize": 2,
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "needs_review": False, "review_reasons": [],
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
    # Kafka delivers at least once: after a restart or a failed attempt some
    # pairs of the batch may already have a report. Don't pay for them twice.
    # Marking them done again is idempotent, and it still matters: if the hash
    # stage re-ran meanwhile, the job's status went back and needs the count.
    done = await asyncio.to_thread(sink.done_pairs, job_id)
    already = [e.pairId for e in events if e.pairId in done]
    if already:
        status, n_done, total = await asyncio.to_thread(sink.mark_pairs_done, job_id, already)
        logger.info(
            "job=%s: %d redelivered pair(s) already have a report | %s %d/%d",
            job_id, len(already), status, n_done, total,
        )
        events = [e for e in events if e.pairId not in done]
        if not events:
            return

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
                source_a=excerpt_source(
                    source_a or "", [(m["startA"], m["endA"]) for m in rep.matches],
                    config.max_source_chars,
                ),
                source_b=excerpt_source(
                    source_b or "", [(m["startB"], m["endB"]) for m in rep.matches],
                    config.max_source_chars,
                ),
                similarity=rep.similarityScore,
                containment=rep.containmentScore,
            ))

        rep_doc = build_report_document(
            rep, report, source_a or "", source_b or "",
            model=analyst.model, group_size=len(group_files), config=config,
        )
        flag_for_review(
            rep_doc, {rep.fileAName: source_a or "", rep.fileBName: source_b or ""}, config,
        )
        await asyncio.to_thread(sink.store_report, job_id, rep_id, rep_doc)

        for pair_id in member_ids:
            if pair_id == rep_id:
                continue
            member = by_id[pair_id]
            doc = build_synthetic_report(dataclasses.asdict(member), rep_doc, len(group_files))
            doc.update(pair_details(member))
            src_a, src_b = await asyncio.gather(
                get_source(member.fileAObjectKey), get_source(member.fileBObjectKey),
            )
            doc["file_a_diff"] = truncate_source(src_a or "", config.report_source_chars)
            doc["file_b_diff"] = truncate_source(src_b or "", config.report_source_chars)
            flag_for_review(
                doc, {member.fileAName: src_a or "", member.fileBName: src_b or ""}, config,
                inherited_from=rep_doc,
            )
            await asyncio.to_thread(sink.store_report, job_id, pair_id, doc)

        status, done, total = await asyncio.to_thread(sink.mark_pairs_done, job_id, member_ids)
        logger.info(
            "[ai-worker] %s → %s (%.2f)%s%s | job=%s %s %d/%d",
            rep_id, report.verdict, report.confidence,
            f" +{len(member_ids) - 1} inherited" if len(member_ids) > 1 else "",
            " | needs review" if rep_doc["needs_review"] else "",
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
