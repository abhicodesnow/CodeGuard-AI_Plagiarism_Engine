"""
Unit tests for handler.py — the ai-worker batch handler.

Storage is a fake in-memory sink and the LLM call is mocked.
Run with: pytest tests/unit/test_handler.py -v
"""
import asyncio
import dataclasses
import os
import sys
from unittest.mock import AsyncMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest

from forensic_analyst import ForensicAnalyst, ForensicReport, PairInput
from handler import AIWorkerConfig, handle_pair_batch
from kafka_client import PermanentFailure
from rate_limiter import TokenBucket, TokenBucketConfig
from schemas import SuspiciousPairEvent  # importable once handler is imported

JOB = "job-1"
SOURCES = {
    "alice.cpp": "int solve(int n) {\n  int s = 0;\n  for (int i = 0; i < n; i++) s += i;\n  return s;\n}\n",
    "bob.cpp":   "int solve(int m) {\n  int t = 0;\n  for (int j = 0; j < m; j++) t += j;\n  return t;\n}\n",
    "carol.cpp": "int solve(int k) {\n  int u = 0;\n  for (int q = 0; q < k; q++) u += q;\n  return u;\n}\n",
}


class FakeSink:
    def __init__(self, sources=None, fail_on_pair=None):
        self.sources = sources if sources is not None else {
            f"extracted/{JOB}/{name}": code for name, code in SOURCES.items()
        }
        self.fail_on_pair = fail_on_pair
        self.fetches: list[tuple[str, str]] = []
        self.reports: dict[str, dict] = {}
        self.done: list[str] = []

    def fetch_source(self, bucket, object_key):
        self.fetches.append((bucket, object_key))
        return self.sources.get(object_key)

    def store_report(self, job_id, pair_id, report):
        if pair_id == self.fail_on_pair:
            raise OSError("MinIO down")
        self.reports[pair_id] = report
        return f"reports/{job_id}/{pair_id}.json"

    def mark_pairs_done(self, job_id, pair_ids):
        self.done.extend(pair_ids)
        return ("AI_ANALYSIS", len(self.done), 0)


def pair(file_a, file_b, score):
    return dataclasses.asdict(SuspiciousPairEvent.create(JOB, file_a, file_b, score))


def make_analyst(with_client=True):
    return ForensicAnalyst(
        openai_client=AsyncMock() if with_client else None,
        rate_limiter=TokenBucket(TokenBucketConfig(rate=100.0, capacity=100.0)),
        semaphore=asyncio.Semaphore(5),
        model="test-model",
    )


def llm_report(pair_id, verdict="LIKELY_PLAGIARISM"):
    return ForensicReport(
        pair_id=pair_id, verdict=verdict, confidence=0.9,
        obfuscation_techniques=["variable renaming"],
        evidence_summary="Both solve() functions use the same accumulation loop.",
        raw_llm_response="{}", is_fallback=False,
    )


CONFIG = AIWorkerConfig(max_source_chars=4000, report_source_chars=20_000)


@pytest.mark.asyncio
async def test_single_pair_is_analysed_with_real_source():
    p = pair("alice.cpp", "bob.cpp", 0.95)
    sink, analyst = FakeSink(), make_analyst()
    analyst.analyse = AsyncMock(return_value=llm_report(p["pairId"]))

    await handle_pair_batch([p], analyst=analyst, sink=sink, config=CONFIG)

    pair_input: PairInput = analyst.analyse.call_args[0][0]
    assert "for (int i = 0; i < n; i++)" in pair_input.source_a
    assert "for (int j = 0; j < m; j++)" in pair_input.source_b
    assert ("codeguard-reports", f"extracted/{JOB}/alice.cpp") in sink.fetches

    report = sink.reports[p["pairId"]]
    assert report["verdict"] == "LIKELY_PLAGIARISM"
    assert report["fileAName"] == "alice.cpp"
    assert report["file_a_diff"] == SOURCES["alice.cpp"]
    assert report["isRepresentative"] is True
    assert report["model"] == "test-model"
    assert sink.done == [p["pairId"]]


@pytest.mark.asyncio
async def test_group_members_inherit_the_representative_verdict():
    ab = pair("alice.cpp", "bob.cpp", 0.95)
    ac = pair("alice.cpp", "carol.cpp", 0.80)
    bc = pair("bob.cpp", "carol.cpp", 0.85)
    sink, analyst = FakeSink(), make_analyst()
    analyst.analyse = AsyncMock(return_value=llm_report(ab["pairId"]))

    await handle_pair_batch([ab, ac, bc], analyst=analyst, sink=sink, config=CONFIG)

    assert analyst.analyse.call_count == 1            # one LLM call for the group
    assert analyst.analyse.call_args[0][0].pair_id == ab["pairId"]
    assert set(sink.reports) == {ab["pairId"], ac["pairId"], bc["pairId"]}
    assert sorted(sink.done) == sorted([ab["pairId"], ac["pairId"], bc["pairId"]])

    member = sink.reports[ac["pairId"]]
    assert member["isRepresentative"] is False
    assert member["representativePairId"] == ab["pairId"]
    assert member["verdict"] == "LIKELY_PLAGIARISM"
    assert member["groupSize"] == 3
    assert member["file_b_diff"] == SOURCES["carol.cpp"]   # its own source, not the rep's
    # Each source fetched once even though files appear in several pairs
    assert len(sink.fetches) == len(set(sink.fetches)) == 3


@pytest.mark.asyncio
async def test_missing_source_gives_fallback_without_llm_call():
    p = pair("alice.cpp", "bob.cpp", 0.95)
    sink, analyst = FakeSink(sources={}), make_analyst()
    analyst.analyse = AsyncMock()

    await handle_pair_batch([p], analyst=analyst, sink=sink, config=CONFIG)

    analyst.analyse.assert_not_called()
    report = sink.reports[p["pairId"]]
    assert report["is_fallback"] is True
    assert report["verdict"] == "INCONCLUSIVE"
    assert "alice.cpp" in report["evidence_summary"]
    assert report["model"] is None
    assert sink.done == [p["pairId"]]                 # the job can still complete


@pytest.mark.asyncio
async def test_without_llm_key_reports_are_fallbacks():
    p = pair("alice.cpp", "bob.cpp", 0.95)
    sink = FakeSink()

    await handle_pair_batch([p], analyst=make_analyst(with_client=False), sink=sink, config=CONFIG)

    report = sink.reports[p["pairId"]]
    assert report["is_fallback"] is True
    assert "LLM_API_KEY" in report["evidence_summary"]
    assert report["file_a_diff"] == SOURCES["alice.cpp"]  # code is still shown
    assert sink.done == [p["pairId"]]


@pytest.mark.asyncio
async def test_redelivered_duplicates_are_processed_once():
    p = pair("alice.cpp", "bob.cpp", 0.95)
    sink, analyst = FakeSink(), make_analyst()
    analyst.analyse = AsyncMock(return_value=llm_report(p["pairId"]))

    await handle_pair_batch([p, dict(p)], analyst=analyst, sink=sink, config=CONFIG)

    assert analyst.analyse.call_count == 1
    assert sink.done == [p["pairId"]]


@pytest.mark.asyncio
async def test_malformed_event_with_ids_still_completes():
    sink = FakeSink()

    await handle_pair_batch(
        [{"jobId": JOB, "pairId": "broken"}],
        analyst=make_analyst(), sink=sink, config=CONFIG,
    )

    assert sink.reports["broken"]["is_fallback"] is True
    assert "malformed" in sink.reports["broken"]["evidence_summary"]
    assert sink.done == ["broken"]


@pytest.mark.asyncio
async def test_unidentifiable_batch_is_a_permanent_failure():
    with pytest.raises(PermanentFailure):
        await handle_pair_batch(
            [{"unexpected": True}], analyst=make_analyst(), sink=FakeSink(), config=CONFIG,
        )


@pytest.mark.asyncio
async def test_storage_error_propagates_after_other_groups_finish():
    ab = pair("alice.cpp", "bob.cpp", 0.95)
    xy = pair("x.cpp", "y.cpp", 0.90)        # independent group
    sources = {
        f"extracted/{JOB}/{n}": c for n, c in {**SOURCES, "x.cpp": "int x;", "y.cpp": "int y;"}.items()
    }
    sink, analyst = FakeSink(sources=sources, fail_on_pair=xy["pairId"]), make_analyst()
    analyst.analyse = AsyncMock(side_effect=lambda pi: llm_report(pi.pair_id))

    with pytest.raises(OSError, match="MinIO down"):
        await handle_pair_batch([ab, xy], analyst=analyst, sink=sink, config=CONFIG)

    # The healthy group was stored and counted; the failed one was not
    assert ab["pairId"] in sink.reports
    assert sink.done == [ab["pairId"]]
