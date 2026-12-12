"""Mocks of the hash-worker's three dependencies (Kafka, Redis, MinIO) for unit tests.

The mock MinIO holds ``test.zip``: the class in ``cpp_samples.CLASS`` (alice,
bob and carol; bob copied alice). A test can put other objects in
``mock_minio_client.objects``: a ``{path: source}`` dict is a ZIP, a string is
a single uploaded source file.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest

from cpp_samples import CLASS
from minio_client import ZipEntry


def zip_entries(files: Mapping[str, str]) -> list[ZipEntry]:
    """What MinIOClient.stream_source_files yields for a ZIP holding *files*."""
    return [
        ZipEntry(filename=path, source_code=source, size_bytes=len(source.encode("utf-8")))
        for path, source in files.items()
    ]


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
    """Mock MinIOClient serving the objects in ``client.objects`` by key."""
    client = MagicMock()
    client.objects = {"test.zip": dict(CLASS)}

    def stream_source_files(bucket: str, object_key: str, **_kwargs: object) -> Iterator[ZipEntry]:
        files = client.objects[object_key]
        assert isinstance(files, dict), f"{object_key} is not a ZIP"
        return iter(zip_entries(files))

    def read_source(bucket: str, object_key: str, max_file_bytes: int = 500_000) -> ZipEntry:
        source = client.objects[object_key]
        assert isinstance(source, str), f"{object_key} is a ZIP"
        return ZipEntry(
            filename=object_key.rsplit("/", 1)[-1],
            source_code=source,
            size_bytes=len(source.encode("utf-8")),
        )

    client.stream_source_files = MagicMock(side_effect=stream_source_files)
    client.read_source = MagicMock(side_effect=read_source)
    client.put_json = MagicMock()
    client.put_text = MagicMock()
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
