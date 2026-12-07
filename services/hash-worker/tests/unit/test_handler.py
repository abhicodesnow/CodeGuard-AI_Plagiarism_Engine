"""handle_job_created: one JOB_CREATED event through the hash stage.

Kafka, Redis and MinIO are mocks (fixtures in tests/unit/conftest.py).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from handler import WorkerConfig, handle_job_created
from state import JobStatus


class TestHandleJobCreatedMissingJobId:
    """Payload without jobId must raise ValueError immediately."""

    @pytest.mark.asyncio
    async def test_handle_job_created_missing_job_id(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock,
    ) -> None:
        payload: dict[str, object] = {
            "submissionZipKey": "test.zip",
            "createdAt": "2026-01-01T00:00:00Z",
        }
        config = WorkerConfig()

        with pytest.raises(ValueError, match="jobId"):
            await handle_job_created(
                payload, kafka=mock_kafka_client, state=mock_state_manager,
                minio=mock_minio_client, config=config,
            )

        mock_state_manager.update_status.assert_not_called()


class TestHandleJobCreatedMissingZipKey:
    """Payload without submissionZipKey must raise ValueError."""

    @pytest.mark.asyncio
    async def test_handle_job_created_missing_zip_key(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock,
    ) -> None:
        payload: dict[str, object] = {
            "jobId": "test-job-001",
            "createdAt": "2026-01-01T00:00:00Z",
        }
        config = WorkerConfig()

        with pytest.raises(ValueError, match="submissionZipKey"):
            await handle_job_created(
                payload, kafka=mock_kafka_client, state=mock_state_manager,
                minio=mock_minio_client, config=config,
            )


class TestHandleJobCreatedEmptyZip:
    """Empty ZIP must set FAILED status and raise ValueError."""

    @pytest.mark.asyncio
    async def test_handle_job_created_empty_zip(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        valid_job_payload: dict[str, str],
    ) -> None:
        empty_minio = MagicMock()
        empty_minio.stream_cpp_files = MagicMock(return_value=iter([]))
        empty_minio.put_json = MagicMock()

        config = WorkerConfig()

        with pytest.raises(ValueError, match=r"No C/C\+\+ files"):
            await handle_job_created(
                valid_job_payload, kafka=mock_kafka_client,
                state=mock_state_manager, minio=empty_minio, config=config,
            )

        # Should have called FAILED
        failed_calls = [
            c for c in mock_state_manager.update_status.call_args_list
            if c[0][1] == JobStatus.FAILED
        ]
        assert len(failed_calls) == 1


class TestHandleJobCreatedProducesPairs:
    """Handler must call produce_suspicious_pair for each suspicious pair."""

    @pytest.mark.asyncio
    async def test_handle_job_created_produces_pairs(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, str],
    ) -> None:
        config = WorkerConfig(threshold=0.0)  # Low threshold to catch all pairs

        await handle_job_created(
            valid_job_payload, kafka=mock_kafka_client,
            state=mock_state_manager, minio=mock_minio_client, config=config,
        )

        # With 2 files and threshold=0.0, we should get at least 1 pair
        assert mock_kafka_client.produce_suspicious_pair.call_count >= 1

        # Produced pairs follow the shared SuspiciousPairEvent contract
        # (shared/schemas.py) that the ai-worker parses.
        for c in mock_kafka_client.produce_suspicious_pair.call_args_list:
            pair = c[0][0]
            for field in ("schemaVersion", "eventType", "jobId", "pairId",
                          "fileAName", "fileBName", "fileAObjectKey",
                          "fileBObjectKey", "similarityScore"):
                assert field in pair, field
            assert pair["eventType"] == "SUSPICIOUS_PAIR"
            assert pair["jobId"] == "test-job-001"
            assert pair["fileAObjectKey"].startswith("extracted/test-job-001/")


class TestHandleJobCreatedProducesJobComplete:
    """produce_job_complete must be called exactly once with correct key."""

    @pytest.mark.asyncio
    async def test_handle_job_created_produces_job_complete(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, str],
    ) -> None:
        config = WorkerConfig()

        await handle_job_created(
            valid_job_payload, kafka=mock_kafka_client,
            state=mock_state_manager, minio=mock_minio_client, config=config,
        )

        mock_kafka_client.produce_job_complete.assert_called_once()
        args = mock_kafka_client.produce_job_complete.call_args[0]
        assert args[0] == "test-job-001"
        assert args[1] == "results/test-job-001.json"


class TestHandleJobCreatedHandsOffToAiWorker:
    """With pairs, the job must end in AI_ANALYSIS with pairs_total recorded
    BEFORE any pair is produced, so the ai-worker can never finish first."""

    @pytest.mark.asyncio
    async def test_ai_analysis_recorded_before_pairs_are_produced(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, str],
    ) -> None:
        order = MagicMock()
        order.attach_mock(mock_state_manager.update_status, "update_status")
        order.attach_mock(mock_kafka_client.produce_suspicious_pair, "produce")

        await handle_job_created(
            valid_job_payload, kafka=mock_kafka_client, state=mock_state_manager,
            minio=mock_minio_client, config=WorkerConfig(threshold=0.0),
        )

        names = [c[0] for c in order.mock_calls]
        first_produce = names.index("produce")
        ai_calls = [
            i for i, c in enumerate(order.mock_calls)
            if c[0] == "update_status" and c[1][1] == JobStatus.AI_ANALYSIS
        ]
        assert ai_calls and ai_calls[-1] < first_produce

        # The final status is AI_ANALYSIS (the ai-worker sets COMPLETE)
        last = mock_state_manager.update_status.call_args_list[-1]
        assert last[0][1] == JobStatus.AI_ANALYSIS
        extra = last.kwargs["extra"]
        assert extra["pairs_total"] == mock_kafka_client.produce_suspicious_pair.call_count
        assert extra["pairs_done"] == 0
        assert extra["total_files"] == 2

    @pytest.mark.asyncio
    async def test_pairs_and_sources_are_persisted(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, str],
    ) -> None:
        await handle_job_created(
            valid_job_payload, kafka=mock_kafka_client, state=mock_state_manager,
            minio=mock_minio_client, config=WorkerConfig(threshold=0.0),
        )

        # Pair metadata goes to Redis for the API gateway
        mock_state_manager.store_pairs.assert_called_once()
        job_id, stored = mock_state_manager.store_pairs.call_args[0]
        assert job_id == "test-job-001"
        files = {p["fileAName"] for p in stored} | {p["fileBName"] for p in stored}
        assert files == {"sol_a.cpp", "sol_b.cpp"}

        # Each flagged file's source is uploaded once, to the reports bucket
        uploads = {c[0][1]: c[0] for c in mock_minio_client.put_text.call_args_list}
        assert set(uploads) == {
            "extracted/test-job-001/sol_a.cpp", "extracted/test-job-001/sol_b.cpp",
        }
        assert all(args[0] == "codeguard-reports" for args in uploads.values())
        assert "int main()" in uploads["extracted/test-job-001/sol_a.cpp"][2]

        # Kafka messages are flushed once, not once per pair
        mock_kafka_client.flush.assert_called_once()

    @pytest.mark.asyncio
    async def test_no_pairs_completes_without_ai(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, str],
    ) -> None:
        with patch("handler.compare_candidates", return_value=[]):
            await handle_job_created(
                valid_job_payload, kafka=mock_kafka_client, state=mock_state_manager,
                minio=mock_minio_client, config=WorkerConfig(),
            )

        mock_kafka_client.produce_suspicious_pair.assert_not_called()
        mock_kafka_client.produce_job_complete.assert_called_once()
        last = mock_state_manager.update_status.call_args_list[-1]
        assert last[0][1] == JobStatus.COMPLETE
        assert last.kwargs["progress"] == 100
        assert last.kwargs["extra"]["pairs_total"] == 0

    @pytest.mark.asyncio
    async def test_failed_kafka_delivery_marks_job_failed(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock, valid_job_payload: dict[str, str],
    ) -> None:
        future = MagicMock()
        future.get.side_effect = RuntimeError("broker unavailable")
        mock_kafka_client.produce_suspicious_pair.return_value = future

        with pytest.raises(RuntimeError, match="broker unavailable"):
            await handle_job_created(
                valid_job_payload, kafka=mock_kafka_client, state=mock_state_manager,
                minio=mock_minio_client, config=WorkerConfig(threshold=0.0),
            )

        last = mock_state_manager.update_status.call_args_list[-1]
        assert last[0][1] == JobStatus.FAILED
        mock_kafka_client.produce_job_complete.assert_not_called()


class TestHandleJobCreatedUsesEventFields:
    """objectKey, bucketName and similarityThreshold come from the event."""

    @pytest.mark.asyncio
    async def test_object_key_bucket_and_threshold_from_event(
        self, mock_kafka_client: MagicMock, mock_state_manager: MagicMock,
        mock_minio_client: MagicMock,
    ) -> None:
        from comparator import compare_candidates

        payload: dict[str, object] = {
            "jobId": "job-evt",
            "bucketName": "custom-bucket",
            "objectKey": "submissions/job-evt.zip",
            "submissionZipKey": "ignored.zip",
            "similarityThreshold": 0.42,
        }
        with patch("handler.compare_candidates", wraps=compare_candidates) as spy:
            await handle_job_created(
                payload, kafka=mock_kafka_client, state=mock_state_manager,
                minio=mock_minio_client, config=WorkerConfig(threshold=0.9),
            )

        args = mock_minio_client.stream_cpp_files.call_args
        assert args[0][:2] == ("custom-bucket", "submissions/job-evt.zip")
        assert spy.call_args.kwargs["threshold"] == pytest.approx(0.42)

    @pytest.mark.parametrize("raw, expected", [
        (None, 0.6), (0.75, 0.75), ("0.8", 0.8), (1.5, 0.6),
        (-0.1, 0.6), ("abc", 0.6), (True, 0.6), (0, 0.0),
    ])
    def test_resolve_threshold(self, raw: object, expected: float) -> None:
        from handler import resolve_threshold

        assert resolve_threshold(raw, 0.6) == pytest.approx(expected)
