"""Restart safety of the hash-worker's Kafka path (unit tests, no infra).

The consumer commits one message at a time, after the handler is done with it,
so a worker that dies mid-job gets the message again. These tests cover the
pieces that make that safe: explicit offsets, skipping jobs that were already
handed off, and the attempt cap that stops a crash loop.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from kafka.errors import CommitFailedError
from kafka.structs import OffsetAndMetadata, TopicPartition

from handler import WorkerConfig, handle_job_created
from kafka_client import HashWorkerKafkaClient, KafkaConfig
from minio_client import ZipEntry

PAYLOAD = {"jobId": "job-1", "objectKey": "submissions/job-1.zip"}


def _kafka_client(messages: list[SimpleNamespace]) -> HashWorkerKafkaClient:
    client = HashWorkerKafkaClient.__new__(HashWorkerKafkaClient)
    client._config = KafkaConfig(
        broker="localhost:9092", consumer_group="hash-workers", input_topic="submissions",
        suspicious_pairs_topic="suspicious-pairs", results_topic="forensic-results",
        dlq_topic="dead-letter", retry_backoff_seconds=0.0, poll_timeout_ms=10,
    )
    client._shutdown = False
    client._consumer = MagicMock()
    batches = [{TopicPartition("submissions", 0): [m]} for m in messages]

    def poll(**_kwargs: object) -> dict:
        if batches:
            return batches.pop(0)
        client._shutdown = True
        return {}

    client._consumer.poll.side_effect = poll
    client._producer = MagicMock()
    return client


def _message(offset: int, value: bytes) -> SimpleNamespace:
    return SimpleNamespace(topic="submissions", partition=0, offset=offset, value=value)


class TestConsumerCommits:
    def test_each_message_commits_its_own_offset(self) -> None:
        handled: list[object] = []

        async def handler(payload: dict[str, object]) -> None:
            handled.append(payload["jobId"])

        client = _kafka_client([
            _message(7, json.dumps({"jobId": "a"}).encode()),
            _message(8, json.dumps({"jobId": "b"}).encode()),
        ])
        client.start(handler)

        assert handled == ["a", "b"]
        commits = [c.args[0] for c in client._consumer.commit.call_args_list]
        tp = TopicPartition("submissions", 0)
        assert commits == [{tp: OffsetAndMetadata(8, "", -1)}, {tp: OffsetAndMetadata(9, "", -1)}]
        client._consumer.poll.assert_called_with(timeout_ms=10, max_records=1)

    def test_undecodable_message_goes_to_dlq_without_wedging_the_loop(self) -> None:
        handled: list[object] = []

        async def handler(payload: dict[str, object]) -> None:
            handled.append(payload["jobId"])

        client = _kafka_client([
            _message(0, b"\xff not json"),
            _message(1, json.dumps({"jobId": "next"}).encode()),
        ])
        client.start(handler)

        assert handled == ["next"]
        dlq = client._producer.send.call_args_list[0]
        assert dlq.args[0] == "dead-letter"
        assert dlq.kwargs["value"]["error"] == "message is not a JSON object"
        assert client._consumer.commit.call_count == 2

    def test_failed_commit_is_logged_not_raised(self) -> None:
        async def handler(payload: dict[str, object]) -> None:
            return None

        client = _kafka_client([_message(0, json.dumps({"jobId": "a"}).encode())])
        client._consumer.commit.side_effect = CommitFailedError("group rebalanced")
        client.start(handler)  # must not raise
        assert client._consumer.commit.call_count == 1


def _state(*, handed_off: bool = False, attempt: int = 1) -> MagicMock:
    state = MagicMock()
    state.is_handed_off.return_value = handed_off
    state.start_attempt.return_value = attempt
    return state


def _minio() -> MagicMock:
    minio = MagicMock()
    code = "int f(int n) { int s = 0; for (int i = 0; i < n; i++) s += i * i; return s; }"
    minio.stream_cpp_files.return_value = iter([
        ZipEntry(filename="a.cpp", source_code=code, size_bytes=len(code)),
        ZipEntry(filename="b.cpp", source_code=code.replace("s", "t"), size_bytes=len(code)),
    ])
    return minio


class TestHandlerRedelivery:
    def test_job_already_handed_off_is_skipped(self) -> None:
        state, minio, kafka = _state(handed_off=True), _minio(), MagicMock()
        asyncio.run(handle_job_created(
            dict(PAYLOAD), kafka=kafka, state=state, minio=minio, config=WorkerConfig(),
        ))
        minio.stream_cpp_files.assert_not_called()
        state.update_status.assert_not_called()
        state.start_attempt.assert_not_called()
        kafka.produce_suspicious_pair.assert_not_called()

    def test_successful_run_marks_the_hand_off_last(self) -> None:
        state, kafka = _state(), MagicMock()
        order = MagicMock()
        order.attach_mock(kafka.produce_job_complete, "produce_job_complete")
        order.attach_mock(state.mark_handed_off, "mark_handed_off")
        asyncio.run(handle_job_created(
            dict(PAYLOAD), kafka=kafka, state=state, minio=_minio(),
            config=WorkerConfig(threshold=0.0),
        ))
        assert [c[0] for c in order.mock_calls] == ["produce_job_complete", "mark_handed_off"]

    def test_failed_run_is_not_marked_handed_off(self) -> None:
        state, minio = _state(), _minio()
        minio.stream_cpp_files.side_effect = RuntimeError("MinIO down")
        with pytest.raises(RuntimeError):
            asyncio.run(handle_job_created(
                dict(PAYLOAD), kafka=MagicMock(), state=state, minio=minio, config=WorkerConfig(),
            ))
        state.mark_handed_off.assert_not_called()

    def test_job_fails_for_good_after_max_attempts(self) -> None:
        state, minio = _state(attempt=6), _minio()
        with pytest.raises(ValueError, match="Gave up after 5 attempts"):
            asyncio.run(handle_job_created(
                dict(PAYLOAD), kafka=MagicMock(), state=state, minio=minio,
                config=WorkerConfig(max_job_attempts=5),
            ))
        minio.stream_cpp_files.assert_not_called()
        status = state.update_status.call_args
        assert status.args[1].value == "FAILED"
        assert "Gave up after 5 attempts" in status.kwargs["message"]

    def test_retry_says_which_attempt_it_is(self) -> None:
        state = _state(attempt=2)
        asyncio.run(handle_job_created(
            dict(PAYLOAD), kafka=MagicMock(), state=state, minio=_minio(),
            config=WorkerConfig(threshold=0.0),
        ))
        first = state.update_status.call_args_list[0]
        assert first.kwargs["message"] == "Streaming ZIP from MinIO (attempt 2)"
