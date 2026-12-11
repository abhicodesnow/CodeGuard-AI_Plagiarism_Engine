"""MinIO and Redis clients against the real services (docker compose stack)."""

from __future__ import annotations

import pytest
import redis as redis_lib

from minio_client import MinIOClient
from state import JobStateManager, JobStatus

pytestmark = pytest.mark.integration


class TestMinIOHealthCheck:
    """MinIOClient.health_check() returns True when MinIO is up."""

    def test_minio_health_check(self, infra) -> None:
        client = MinIOClient(
            endpoint=infra.minio_endpoint,
            access_key=infra.minio_access_key,
            secret_key=infra.minio_secret_key,
            secure=False,
        )
        assert client.health_check() is True


class TestRedisHealthCheck:
    """JobStateManager.health_check() returns True when Redis is up."""

    def test_redis_health_check(self, infra) -> None:
        manager = JobStateManager(redis_url=infra.redis_url)
        assert manager.health_check() is True


class TestRedisStateRoundTrip:
    """Write status → read it back → verify all fields."""

    def test_redis_state_round_trip(self, infra) -> None:
        manager = JobStateManager(redis_url=infra.redis_url)
        r = redis_lib.from_url(infra.redis_url, decode_responses=True)
        job_id = "test-roundtrip-001"

        try:
            manager.update_status(job_id, JobStatus.COMPARING, progress=75, message="Comparing submissions")
            result = manager.get_status(job_id)

            assert result is not None
            assert result["status"] == "COMPARING"
            assert result["progress"] == "75"
            assert result["message"] == "Comparing submissions"
            assert "updated_at" in result

            # TTL should be set
            ttl = r.ttl(f"job:{job_id}:status")
            assert ttl > 0, f"TTL should be positive, got {ttl}"
        finally:
            r.delete(f"job:{job_id}:status")


class TestRedisJobPairsRoundTrip:
    """Write pair IDs → read them back."""

    def test_redis_job_pairs_round_trip(self, infra) -> None:
        manager = JobStateManager(redis_url=infra.redis_url)
        job_id = "test-pairs-001"

        try:
            manager.set_job_pairs(job_id, ["pair-aaa", "pair-bbb", "pair-ccc"])
            result = manager.get_job_pairs(job_id)
            assert result == ["pair-aaa", "pair-bbb", "pair-ccc"]
        finally:
            redis_lib.from_url(infra.redis_url, decode_responses=True).delete(f"job:{job_id}:pairs")
