"""Mocks of the hash-worker's three dependencies (Kafka, Redis, MinIO) for unit tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from minio_client import ZipEntry


@pytest.fixture
def mock_kafka_client() -> MagicMock:
    """Mock HashWorkerKafkaClient with all producer methods stubbed."""
    client = MagicMock()
    client.produce_suspicious_pair = MagicMock()
    client.produce_job_complete = MagicMock()
    client.produce_to_dlq = MagicMock()
    return client


@pytest.fixture
def mock_state_manager() -> MagicMock:
    """Mock JobStateManager with update_status and publish_event stubbed.

    Behaves like a job seen for the first time: not handed off, attempt 1.
    """
    mgr = MagicMock()
    mgr.update_status = MagicMock()
    mgr.publish_event = MagicMock()
    mgr.is_handed_off = MagicMock(return_value=False)
    mgr.start_attempt = MagicMock(return_value=1)
    return mgr


@pytest.fixture
def mock_minio_client() -> MagicMock:
    """Mock MinIOClient returning 2 C++ files from stream_cpp_files."""
    client = MagicMock()
    client.stream_cpp_files = MagicMock(return_value=iter([
        ZipEntry(
            filename="sol_a.cpp",
            source_code="int main(){ int x=0; for(int i=0;i<10;i++){x+=i;} return x; }",
            size_bytes=62,
        ),
        ZipEntry(
            filename="sol_b.cpp",
            source_code="int main(){ int y=0; for(int j=0;j<10;j++){y+=j;} return y; }",
            size_bytes=62,
        ),
    ]))
    client.put_json = MagicMock()
    client.health_check = MagicMock(return_value=True)
    return client


@pytest.fixture
def valid_job_payload() -> dict[str, str]:
    """Valid JOB_CREATED event payload for testing."""
    return {
        "jobId": "test-job-001",
        "submissionZipKey": "test.zip",
        "createdAt": "2026-01-01T00:00:00Z",
    }
