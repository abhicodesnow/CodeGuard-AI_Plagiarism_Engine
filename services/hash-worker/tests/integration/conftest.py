"""Integration tests run against the docker compose stack, as this machine sees it.

The defaults are the ports docker-compose.yml publishes on the host (MinIO 9000,
Redis 6380, Kafka's EXTERNAL listener 9093). The worker's own environment
variables point the tests elsewhere (`make test-integration` sets them).

Start the stack first: `make infra-up` (it also creates the topics and buckets).
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass

import pytest


@dataclass(frozen=True)
class Infra:
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    submissions_bucket: str
    reports_bucket: str
    redis_host: str
    redis_port: int
    kafka_brokers: str

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}"

    def addresses(self) -> dict[str, tuple[str, int]]:
        def split(host_port: str) -> tuple[str, int]:
            host, port = host_port.rsplit(":", 1)
            return host, int(port)

        return {
            "MinIO": split(self.minio_endpoint),
            "Redis": (self.redis_host, self.redis_port),
            "Kafka": split(self.kafka_brokers.split(",")[0]),
        }


def _infra_from_env() -> Infra:
    env = os.environ.get
    endpoint = env("MINIO_ENDPOINT", "localhost:9000")
    if ":" not in endpoint:  # as main.py reads it: host in MINIO_ENDPOINT, port in MINIO_PORT
        endpoint = f"{endpoint}:{env('MINIO_PORT', '9000')}"
    return Infra(
        minio_endpoint=endpoint,
        minio_access_key=env("MINIO_ACCESS_KEY", "codeguard"),
        minio_secret_key=env("MINIO_SECRET_KEY", "codeguard-secret-change-in-prod"),
        submissions_bucket=env("MINIO_BUCKET_SUBMISSIONS", "codeguard-submissions"),
        reports_bucket=env("MINIO_BUCKET_REPORTS", "codeguard-reports"),
        redis_host=env("REDIS_HOST", "localhost"),
        redis_port=int(env("REDIS_PORT", "6380")),
        kafka_brokers=env("KAFKA_BROKERS", "localhost:9093"),
    )


@pytest.fixture(scope="session")
def infra() -> Infra:
    """Where the stack is. Fails every test at once, with a hint, if it isn't up."""
    settings = _infra_from_env()
    down = []
    for name, (host, port) in settings.addresses().items():
        try:
            socket.create_connection((host, port), timeout=3).close()
        except OSError as exc:
            down.append(f"{name} at {host}:{port} ({exc})")
    if down:
        pytest.fail(
            "integration tests need the docker compose stack; can't reach "
            + "; ".join(down)
            + ". Start it with `make infra-up`, or run only the unit tests: pytest tests/unit",
            pytrace=False,
        )
    return settings
