"""handle_job_created: one JOB_CREATED event through the hash stage.

Kafka, Redis and MinIO are mocks (fixtures in tests/unit/conftest.py). The
upload is ``cpp_samples.CLASS``: alice, bob (who copied alice) and carol.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from comparator import Match
from cpp_samples import ALICE, CAROL, STARTER, STARTER_CLASS
from handler import WorkerConfig, handle_job_created, pair_event, resolve_threshold
from minio_client import ZipRejected
from pipeline import DEFAULT_THRESHOLD, FlaggedPair, flag_pairs
from schemas import SUSPICIOUS_PAIR_FIELDS, SUSPICIOUS_PAIR_SCHEMA_VERSION, SuspiciousPairEvent
from state import JobStatus
from submissions import Submission, file_header

JOB = "test-job-001"


async def _run(
    payload: dict[str, object],
    kafka: MagicMock,
    state: MagicMock,
    minio: MagicMock,
    config: WorkerConfig | None = None,
) -> None:
    await handle_job_created(
        payload, kafka=kafka, state=state, minio=minio, config=config or WorkerConfig(),
    )


def _produced(kafka: MagicMock) -> list[dict[str, object]]:
    return [c.args[0] for c in kafka.produce_suspicious_pair.call_args_list]


def _statuses(state: MagicMock) -> list[JobStatus]:
    return [c.args[1] for c in state.update_status.call_args_list]


def _last_status(state: MagicMock):  # noqa: ANN202 — a mock call
    return state.update_status.call_args_list[-1]


def _results(minio: MagicMock) -> dict[str, object]:
    minio.put_json.assert_called_once()
    return minio.put_json.call_args.kwargs["data"]


class TestPayload:
    async def test_missing_job_id(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock,
    ) -> None:
        with pytest.raises(ValueError, match="jobId"):
            await _run({"submissionZipKey": "test.zip"},
                       mock_kafka_client, mock_state_manager, mock_minio_client)
        mock_state_manager.update_status.assert_not_called()

    async def test_missing_zip_key(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock,
    ) -> None:
        with pytest.raises(ValueError, match="submissionZipKey"):
            await _run({"jobId": JOB}, mock_kafka_client, mock_state_manager, mock_minio_client)

    async def test_base_code_key_must_be_a_string(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        with pytest.raises(ValueError, match="baseCodeKey"):
            await _run({**valid_job_payload, "baseCodeKey": ["a.zip"]},
                       mock_kafka_client, mock_state_manager, mock_minio_client)
        mock_state_manager.update_status.assert_not_called()

    async def test_object_key_bucket_and_threshold_come_from_the_event(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock,
    ) -> None:
        mock_minio_client.objects["submissions/job-evt.zip"] = mock_minio_client.objects["test.zip"]
        payload: dict[str, object] = {
            "jobId": "job-evt",
            "bucketName": "custom-bucket",
            "objectKey": "submissions/job-evt.zip",
            "submissionZipKey": "ignored.zip",
            "similarityThreshold": 0.42,
        }
        with patch("handler.flag_pairs", wraps=flag_pairs) as spy:
            await _run(payload, mock_kafka_client, mock_state_manager, mock_minio_client,
                       WorkerConfig(threshold=0.9))

        args = mock_minio_client.stream_cpp_files.call_args
        assert args.args[:2] == ("custom-bucket", "submissions/job-evt.zip")
        assert spy.call_args.args[1] == pytest.approx(0.42)

    async def test_without_a_threshold_the_default_applies(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        with patch("handler.flag_pairs", wraps=flag_pairs) as spy:
            await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        assert spy.call_args.args[1] == pytest.approx(DEFAULT_THRESHOLD)
        assert _results(mock_minio_client)["threshold"] == pytest.approx(DEFAULT_THRESHOLD)

    @pytest.mark.parametrize(("raw", "expected"), [
        (None, 0.6), (0.75, 0.75), ("0.8", 0.8), (1.5, 0.6),
        (-0.1, 0.6), ("abc", 0.6), (True, 0.6), (0, 0.0),
    ])
    def test_resolve_threshold(self, raw: object, expected: float) -> None:
        assert resolve_threshold(raw, 0.6) == pytest.approx(expected)


class TestUnusableUploads:
    async def test_no_sources_fails_the_job(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        mock_minio_client.objects["test.zip"] = {}
        with pytest.raises(ValueError, match=r"No C/C\+\+ files"):
            await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        assert _statuses(mock_state_manager).count(JobStatus.FAILED) == 1

    async def test_one_submission_fails_the_job(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        mock_minio_client.objects["test.zip"] = {"hw/alice.cpp": ALICE}
        with pytest.raises(ValueError, match="Fewer than 2 submissions"):
            await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        last = _last_status(mock_state_manager)
        assert last.args[1] == JobStatus.FAILED
        assert last.kwargs["message"].startswith("Need at least 2 submissions to compare; found 1")
        mock_kafka_client.produce_job_complete.assert_not_called()

    async def test_too_many_submissions_fails_the_job(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        with pytest.raises(ValueError, match="Too many submissions"):
            await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client,
                       WorkerConfig(max_submissions=2))
        last = _last_status(mock_state_manager)
        assert last.args[1] == JobStatus.FAILED
        assert "holds 3 submissions; at most 2" in last.kwargs["message"]

    async def test_rejected_zip_fails_the_job(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        mock_minio_client.stream_cpp_files.side_effect = ZipRejected("not a valid ZIP file")
        with pytest.raises(ZipRejected):
            await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        assert _last_status(mock_state_manager).kwargs["message"] == "ZIP rejected: not a valid ZIP file"


class TestSuspiciousPairs:
    async def test_the_copy_is_the_one_pair_produced(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        [pair] = _produced(mock_kafka_client)
        assert set(pair) == set(SUSPICIOUS_PAIR_FIELDS)
        assert pair["rank"] == 1
        assert pair["schemaVersion"] == SUSPICIOUS_PAIR_SCHEMA_VERSION == 2
        assert pair["eventType"] == "SUSPICIOUS_PAIR"
        assert pair["jobId"] == JOB
        assert (pair["fileAName"], pair["fileBName"]) == ("alice", "bob")
        assert pair["fileAObjectKey"] == f"extracted/{JOB}/alice"
        assert pair["fileBObjectKey"] == f"extracted/{JOB}/bob"
        assert pair["filesA"] == ["main.cpp", "main_old.cpp"]
        assert pair["filesB"] == ["main.cpp", "stats.h"]
        assert pair["similarityScore"] > 0.9
        assert pair["containmentScore"] > 0.9
        assert pair["sharedFingerprints"] >= 10
        assert 0 < pair["matchedLinesA"] <= pair["linesA"]
        assert 0 < pair["matchedLinesB"] <= pair["linesB"]

    async def test_pairs_are_ranked_most_similar_first(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        # dan hands in alice's code too: three flagged pairs
        mock_minio_client.objects["test.zip"] = {**mock_minio_client.objects["test.zip"], "dan/main.cpp": ALICE}
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        pairs = _produced(mock_kafka_client)
        assert len(pairs) == 3
        assert [p["rank"] for p in pairs] == [1, 2, 3]
        scores = [p["similarityScore"] for p in pairs]
        assert scores == sorted(scores, reverse=True)
        assert {pairs[0]["fileAName"], pairs[0]["fileBName"]} == {"alice", "dan"}   # the exact copy
        assert SuspiciousPairEvent.from_payload(pairs[2]).rank == 3

    async def test_matches_are_line_ranges_the_ai_worker_accepts(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        [pair] = _produced(mock_kafka_client)
        matches = pair["matches"]
        assert matches
        for m in matches:
            assert set(m) == {"startA", "endA", "startB", "endB"}
            assert 1 <= m["startA"] <= m["endA"] <= pair["linesA"]
            assert 1 <= m["startB"] <= m["endB"] <= pair["linesB"]
        # What the ai-worker parses is what was sent
        parsed = SuspiciousPairEvent.from_payload(pair)
        assert parsed.matches == matches
        assert parsed.filesA == pair["filesA"]

    async def test_documents_of_flagged_submissions_are_stored(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        uploads = {c.args[1]: c.args for c in mock_minio_client.put_text.call_args_list}
        assert set(uploads) == {f"extracted/{JOB}/alice", f"extracted/{JOB}/bob"}  # not carol
        assert all(args[0] == "codeguard-reports" for args in uploads.values())
        alice = uploads[f"extracted/{JOB}/alice"][2]
        assert alice.startswith(file_header("main.cpp") + "\n#include <iostream>")
        assert file_header("main_old.cpp") in alice

    async def test_pairs_are_stored_in_redis(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        mock_state_manager.store_pairs.assert_called_once()
        job_id, stored = mock_state_manager.store_pairs.call_args.args
        assert job_id == JOB
        assert stored == _produced(mock_kafka_client)

    async def test_results_summary(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        assert mock_minio_client.put_json.call_args.kwargs["object_key"] == f"results/{JOB}.json"
        results = _results(mock_minio_client)
        assert results["totalSubmissions"] == 3
        assert results["totalFiles"] == 5
        assert [s["name"] for s in results["submissions"]] == ["alice", "bob", "carol"]
        assert results["submissions"][0]["files"] == ["main.cpp", "main_old.cpp"]
        assert results["settings"] == {
            "k": 12, "w": 6, "commonCodeFraction": 0.3, "commonCodeMinSubmissions": 5,
            "minSharedFingerprints": 10,
        }
        assert results["starterCode"] is None
        assert results["commonCode"]["maxSubmissions"] == 2
        assert results["totalPossiblePairs"] == 3
        assert results["comparedPairs"] <= 3
        assert [p["pairId"] for p in results["suspiciousPairs"]] == [
            p["pairId"] for p in _produced(mock_kafka_client)
        ]

    async def test_ai_analysis_is_recorded_before_pairs_are_produced(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        order = MagicMock()
        order.attach_mock(mock_state_manager.update_status, "update_status")
        order.attach_mock(mock_kafka_client.produce_suspicious_pair, "produce")

        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        names = [c[0] for c in order.mock_calls]
        first_produce = names.index("produce")
        ai_calls = [
            i for i, c in enumerate(order.mock_calls)
            if c[0] == "update_status" and c[1][1] == JobStatus.AI_ANALYSIS
        ]
        assert ai_calls and ai_calls[-1] < first_produce

        # The ai-worker sets COMPLETE; the hash worker leaves the job in AI_ANALYSIS
        last = _last_status(mock_state_manager)
        assert last.args[1] == JobStatus.AI_ANALYSIS
        assert last.kwargs["extra"] == {
            "total_files": 5,
            "total_submissions": 3,
            "skipped_files": 0,
            "common_fingerprints": last.kwargs["extra"]["common_fingerprints"],
            "pairs_total": 1,
            "pairs_done": 0,
        }
        mock_kafka_client.flush.assert_called_once()
        mock_kafka_client.produce_job_complete.assert_called_once_with(JOB, f"results/{JOB}.json")

    async def test_no_pairs_completes_without_ai(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        mock_minio_client.objects["test.zip"] = {"alice/main.cpp": ALICE, "carol/main.cpp": CAROL}
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        mock_kafka_client.produce_suspicious_pair.assert_not_called()
        mock_kafka_client.produce_job_complete.assert_called_once()
        mock_minio_client.put_text.assert_not_called()
        last = _last_status(mock_state_manager)
        assert last.args[1] == JobStatus.COMPLETE
        assert last.kwargs["progress"] == 100
        assert last.kwargs["message"] == "Complete: no suspicious pairs among 2 submissions (2 files)"
        assert last.kwargs["extra"]["pairs_total"] == 0

    async def test_failed_kafka_delivery_marks_the_job_failed(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        future = MagicMock()
        future.get.side_effect = RuntimeError("broker unavailable")
        mock_kafka_client.produce_suspicious_pair.return_value = future

        with pytest.raises(RuntimeError, match="broker unavailable"):
            await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        assert _last_status(mock_state_manager).args[1] == JobStatus.FAILED
        mock_kafka_client.produce_job_complete.assert_not_called()


class TestStarterCode:
    @pytest.fixture(autouse=True)
    def _starter_class(self, mock_minio_client: MagicMock) -> None:
        mock_minio_client.objects["test.zip"] = dict(STARTER_CLASS)
        mock_minio_client.objects["submissions/test-job-001-base.zip"] = {"lab/table.cpp": STARTER}
        mock_minio_client.objects["submissions/test-job-001-base.cpp"] = STARTER

    async def test_without_it_the_starter_code_flags_a_pair(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        await _run(valid_job_payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        assert [(p["fileAName"], p["fileBName"]) for p in _produced(mock_kafka_client)] == [
            ("dave", "erin"),
        ]

    async def test_a_starter_zip_is_removed(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        payload = {**valid_job_payload, "baseCodeKey": "submissions/test-job-001-base.zip"}
        await _run(payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        keys = [c.args[1] for c in mock_minio_client.stream_cpp_files.call_args_list]
        assert keys == ["test.zip", "submissions/test-job-001-base.zip"]
        mock_kafka_client.produce_suspicious_pair.assert_not_called()

        comparing = [c for c in mock_state_manager.update_status.call_args_list
                     if c.args[1] == JobStatus.COMPARING]
        assert comparing[0].kwargs["message"].endswith("(starter code removed)")
        last = _last_status(mock_state_manager)
        assert last.args[1] == JobStatus.COMPLETE
        assert last.kwargs["extra"]["base_fingerprints"] > 50
        starter = _results(mock_minio_client)["starterCode"]
        assert starter["files"] == ["lab/table.cpp"]
        assert starter["fingerprints"] == last.kwargs["extra"]["base_fingerprints"]

    async def test_a_single_starter_file_is_removed(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        payload = {**valid_job_payload, "baseCodeKey": "submissions/test-job-001-base.cpp"}
        await _run(payload, mock_kafka_client, mock_state_manager, mock_minio_client)

        mock_minio_client.read_source.assert_called_once()
        assert mock_minio_client.read_source.call_args.args[1] == "submissions/test-job-001-base.cpp"
        mock_kafka_client.produce_suspicious_pair.assert_not_called()
        assert _results(mock_minio_client)["starterCode"]["files"] == ["test-job-001-base.cpp"]

    async def test_a_starter_zip_without_sources_fails_the_job(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        mock_minio_client.objects["submissions/test-job-001-base.zip"] = {}
        payload = {**valid_job_payload, "baseCodeKey": "submissions/test-job-001-base.zip"}
        with pytest.raises(ValueError, match="no C/C\\+\\+ source files"):
            await _run(payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        last = _last_status(mock_state_manager)
        assert last.args[1] == JobStatus.FAILED
        assert last.kwargs["message"].startswith("The starter code ZIP has no C/C++ source files")
        mock_kafka_client.produce_job_complete.assert_not_called()

    async def test_a_rejected_starter_zip_fails_the_job(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, object],
    ) -> None:
        serve = mock_minio_client.stream_cpp_files.side_effect

        def stream(bucket: str, key: str, **kwargs: object):  # noqa: ANN202
            if key.endswith("-base.zip"):
                raise ZipRejected("not a valid ZIP file")
            return serve(bucket, key, **kwargs)

        mock_minio_client.stream_cpp_files.side_effect = stream
        payload = {**valid_job_payload, "baseCodeKey": "submissions/test-job-001-base.zip"}
        with pytest.raises(ZipRejected):
            await _run(payload, mock_kafka_client, mock_state_manager, mock_minio_client)
        assert _last_status(mock_state_manager).kwargs["message"] == (
            "Starter code rejected: not a valid ZIP file"
        )


class TestPairEvent:
    def test_only_the_longest_matches_are_sent(self) -> None:
        sub = Submission(name="a", files=["a.cpp"], document="x\n" * 100)
        other = Submission(name="b", files=["b.cpp"], document="x\n" * 100)
        matches = [Match(i * 10 + 1, i * 10 + 1 + length, 1, 1 + length, fingerprints=2)
                   for i, length in enumerate([1, 5, 2, 7, 3])]
        flagged = FlaggedPair(a=sub, b=other, similarity=0.5, containment=0.6, shared=20,
                              size_a=40, size_b=40, matches=matches)
        with patch("handler.MAX_MATCHES_PER_PAIR", 2):
            event = pair_event(JOB, flagged)
        # The 2 longest, in A's order; matched lines still count every match
        assert [m["startA"] for m in event.matches] == [11, 31]
        assert event.matchedLinesA == flagged.matched_lines_a == 2 + 6 + 3 + 8 + 4
        assert event.linesA == 100


class TestWorkerConfig:
    def test_detection_settings_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name, value in {
            "WINNOW_K": "9", "WINNOW_W": "5", "COMMON_CODE_FRACTION": "0.5",
            "COMMON_CODE_MIN_SUBMISSIONS": "3", "MIN_SHARED_FINGERPRINTS": "4",
            "MAX_SUBMISSIONS": "100", "SUSPICIOUS_PAIR_THRESHOLD": "0.55",
            "MAX_NESTED_ZIP_BYTES": "1000",
        }.items():
            monkeypatch.setenv(name, value)
        config = WorkerConfig.from_env()
        p = config.params
        assert (p.k, p.w, p.common_fraction, p.common_minimum, p.min_shared) == (9, 5, 0.5, 3, 4)
        assert config.max_submissions == 100
        assert config.threshold == pytest.approx(0.55)
        assert config.zip_limits.max_nested_zip_bytes == 1000

    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("WINNOW_K", "WINNOW_W", "COMMON_CODE_FRACTION", "SUSPICIOUS_PAIR_THRESHOLD"):
            monkeypatch.delenv(name, raising=False)
        config = WorkerConfig.from_env()
        assert config.threshold == DEFAULT_THRESHOLD
        assert (config.params.k, config.params.w) == (12, 6)

    def test_a_setting_out_of_range_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("COMMON_CODE_FRACTION", "2")
        with pytest.raises(ValueError, match="common_fraction"):
            WorkerConfig.from_env()
