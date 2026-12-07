"""HashWorkerKafkaClient: retries, dead-lettering, commits and graceful shutdown.

The consumer and producer are mocks; see test_redelivery.py for what happens
to a message after a crash.
"""

from __future__ import annotations

import asyncio
import json
import threading
from unittest.mock import MagicMock


class TestRetryLogicRetriesOnTransientFailure:
    """Handler retried on first 2 failures, succeeds on 3rd."""

    def test_retry_logic_retries_on_transient_failure(self) -> None:
        from kafka_client import HashWorkerKafkaClient, KafkaConfig

        call_count = 0

        async def flaky_handler(payload: dict[str, object]) -> None:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise RuntimeError("transient failure")

        config = KafkaConfig(
            broker="localhost:9092",
            consumer_group="hash-workers",
            input_topic="submissions",
            suspicious_pairs_topic="suspicious-pairs",
            results_topic="forensic-results",
            dlq_topic="dead-letter",
            max_retries=3,
            retry_backoff_seconds=0.01,  # Fast for testing
        )

        client = HashWorkerKafkaClient.__new__(HashWorkerKafkaClient)
        client._config = config
        client._consumer = MagicMock()
        client._producer = MagicMock()
        client._shutdown = False

        loop = asyncio.new_event_loop()
        try:
            payload = {"jobId": "test"}
            raw = json.dumps(payload).encode("utf-8")
            client._process_with_retry(flaky_handler, payload, raw, loop)
        finally:
            loop.close()

        assert call_count == 3
        client._consumer.commit.assert_called_once()
        client._producer.send.assert_not_called()  # No DLQ


class TestRetryLogicRoutesToDlqAfterMaxRetries:
    """Handler always fails → DLQ after max_retries."""

    def test_retry_logic_routes_to_dlq_after_max_retries(self) -> None:
        from kafka_client import HashWorkerKafkaClient, KafkaConfig

        call_count = 0

        async def always_fail(payload: dict[str, object]) -> None:
            nonlocal call_count
            call_count += 1
            raise RuntimeError("permanent failure")

        config = KafkaConfig(
            broker="localhost:9092",
            consumer_group="hash-workers",
            input_topic="submissions",
            suspicious_pairs_topic="suspicious-pairs",
            results_topic="forensic-results",
            dlq_topic="dead-letter",
            max_retries=3,
            retry_backoff_seconds=0.01,
        )

        client = HashWorkerKafkaClient.__new__(HashWorkerKafkaClient)
        client._config = config
        client._consumer = MagicMock()
        client._producer = MagicMock()
        client._shutdown = False

        loop = asyncio.new_event_loop()
        try:
            payload = {"jobId": "test"}
            raw = json.dumps(payload).encode("utf-8")
            client._process_with_retry(always_fail, payload, raw, loop)
        finally:
            loop.close()

        assert call_count == 3
        client._consumer.commit.assert_called_once()
        # DLQ message was sent
        assert client._producer.send.call_count == 1
        dlq_call = client._producer.send.call_args
        assert dlq_call[0][0] == "dead-letter"


class TestRetryLogicNoRetryOnValueError:
    """ValueError skips retries, goes straight to DLQ."""

    def test_retry_logic_no_retry_on_value_error(self) -> None:
        from kafka_client import HashWorkerKafkaClient, KafkaConfig

        call_count = 0

        async def value_error_handler(payload: dict[str, object]) -> None:
            nonlocal call_count
            call_count += 1
            raise ValueError("bad payload")

        config = KafkaConfig(
            broker="localhost:9092",
            consumer_group="hash-workers",
            input_topic="submissions",
            suspicious_pairs_topic="suspicious-pairs",
            results_topic="forensic-results",
            dlq_topic="dead-letter",
            max_retries=3,
            retry_backoff_seconds=0.01,
        )

        client = HashWorkerKafkaClient.__new__(HashWorkerKafkaClient)
        client._config = config
        client._consumer = MagicMock()
        client._producer = MagicMock()
        client._shutdown = False

        loop = asyncio.new_event_loop()
        try:
            payload = {"jobId": "test"}
            raw = json.dumps(payload).encode("utf-8")
            client._process_with_retry(value_error_handler, payload, raw, loop)
        finally:
            loop.close()

        assert call_count == 1  # No retries
        client._consumer.commit.assert_called_once()
        assert client._producer.send.call_count == 1  # DLQ


class TestManualCommitOnlyOnSuccessOrDlq:
    """commit() must never be called mid-retry."""

    def test_manual_commit_only_on_success_or_dlq(self) -> None:
        from kafka_client import HashWorkerKafkaClient, KafkaConfig

        attempt_count = 0

        original_commit = MagicMock()

        async def fail_twice(payload: dict[str, object]) -> None:
            nonlocal attempt_count
            attempt_count += 1
            if attempt_count < 3:
                # Record that commit should NOT have been called yet
                assert original_commit.call_count == 0, (
                    f"commit() called during retry attempt {attempt_count}"
                )
                raise RuntimeError("transient")

        config = KafkaConfig(
            broker="localhost:9092",
            consumer_group="hash-workers",
            input_topic="submissions",
            suspicious_pairs_topic="suspicious-pairs",
            results_topic="forensic-results",
            dlq_topic="dead-letter",
            max_retries=3,
            retry_backoff_seconds=0.01,
        )

        client = HashWorkerKafkaClient.__new__(HashWorkerKafkaClient)
        client._config = config
        client._consumer = MagicMock()
        client._consumer.commit = original_commit
        client._producer = MagicMock()
        client._shutdown = False

        loop = asyncio.new_event_loop()
        try:
            payload = {"jobId": "test"}
            raw = json.dumps(payload).encode("utf-8")
            client._process_with_retry(fail_twice, payload, raw, loop)
        finally:
            loop.close()

        # Commit called exactly once — after success
        original_commit.assert_called_once()


class TestSigtermDrainsInflight:
    """SIGTERM mid-processing: current message completes, close() called."""

    def test_sigterm_drains_inflight(self) -> None:
        from kafka_client import HashWorkerKafkaClient, KafkaConfig

        processing_started = threading.Event()
        processing_done = threading.Event()

        async def slow_handler(payload: dict[str, object]) -> None:
            processing_started.set()
            # Simulate work
            await asyncio.sleep(0.1)
            processing_done.set()

        config = KafkaConfig(
            broker="localhost:9092",
            consumer_group="hash-workers",
            input_topic="submissions",
            suspicious_pairs_topic="suspicious-pairs",
            results_topic="forensic-results",
            dlq_topic="dead-letter",
            max_retries=3,
            retry_backoff_seconds=0.01,
            poll_timeout_ms=100,
        )

        client = HashWorkerKafkaClient.__new__(HashWorkerKafkaClient)
        client._config = config
        client._shutdown = False

        # Mock consumer to return one message then empty
        mock_message = MagicMock()
        mock_message.value = {"jobId": "test-sigterm"}

        mock_tp = MagicMock()
        client._consumer = MagicMock()
        client._consumer.poll = MagicMock(
            side_effect=[
                {mock_tp: [mock_message]},  # First poll: one message
            ]
        )
        client._consumer.commit = MagicMock()
        client._producer = MagicMock()

        def run_consumer() -> None:
            client.start(slow_handler)

        thread = threading.Thread(target=run_consumer)
        thread.start()

        # Wait for processing to start, then signal shutdown
        processing_started.wait(timeout=5)
        client._shutdown = True

        thread.join(timeout=10)

        # Message should have completed
        assert processing_done.is_set(), "In-flight message was not completed"
        client._consumer.commit.assert_called_once()
