"""The Kafka consumer path (main.py --kafka) against the real broker, MinIO and Redis."""

from __future__ import annotations

import base64
import io
import json
import threading
import time
import uuid
import zipfile

import pytest
import redis as redis_lib
from kafka import KafkaConsumer as RawConsumer
from kafka import KafkaProducer as RawProducer
from kafka.structs import OffsetAndMetadata, TopicPartition
from minio import Minio

from cpp_samples import CLASS
from handler import WorkerConfig, handle_job_created
from kafka_client import HashWorkerKafkaClient, KafkaConfig
from minio_client import MinIOClient
from state import JobStateManager

pytestmark = pytest.mark.integration


def _zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _kafka_config(infra, group: str, **overrides: object) -> KafkaConfig:
    return KafkaConfig(
        broker=infra.kafka_brokers,
        consumer_group=group,
        input_topic="submissions",
        suspicious_pairs_topic="suspicious-pairs",
        results_topic="forensic-results",
        dlq_topic="dead-letter",
        **overrides,
    )


def _worker_minio(infra) -> MinIOClient:
    return MinIOClient(
        endpoint=infra.minio_endpoint,
        access_key=infra.minio_access_key,
        secret_key=infra.minio_secret_key,
        secure=False,
    )


def _start_worker(client: HashWorkerKafkaClient, infra, config: WorkerConfig) -> threading.Thread:
    """Run the consumer loop in a background thread, as main.py --kafka does."""
    minio_cl = _worker_minio(infra)
    state_mgr = JobStateManager(redis_url=infra.redis_url)

    def run_worker() -> None:
        client.start(
            handler=lambda p: handle_job_created(
                p, kafka=client, state=state_mgr, minio=minio_cl, config=config,
            )
        )

    thread = threading.Thread(target=run_worker, daemon=True)
    thread.start()
    return thread


def _partitions(consumer: RawConsumer, topic: str) -> list[TopicPartition]:
    partitions = consumer.partitions_for_topic(topic)
    assert partitions, f"topic {topic!r} does not exist: run make infra-up"
    return [TopicPartition(topic, p) for p in sorted(partitions)]


def _start_group_at_end(infra, group: str, topic: str = "submissions") -> None:
    """Commit the topic's current end offsets for *group*.

    A new group would start at the beginning of the topic and work through
    every earlier upload and test message first. From the end, a worker in the
    group reads only what the test produces next.
    """
    consumer = RawConsumer(
        bootstrap_servers=infra.kafka_brokers, group_id=group, enable_auto_commit=False,
    )
    try:
        partitions = _partitions(consumer, topic)
        consumer.assign(partitions)
        consumer.commit({
            tp: OffsetAndMetadata(end, "", -1)
            for tp, end in consumer.end_offsets(partitions).items()
        })
    finally:
        consumer.close()


def _wait_for_dlq_event(infra, marker: str, timeout: float) -> dict[str, object] | None:
    """The dead-letter event whose original message contains *marker*, or None."""
    consumer = RawConsumer(bootstrap_servers=infra.kafka_brokers, enable_auto_commit=False)
    try:
        partitions = _partitions(consumer, "dead-letter")
        consumer.assign(partitions)
        consumer.seek_to_beginning(*partitions)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for records in consumer.poll(timeout_ms=500).values():
                for record in records:
                    event = json.loads(record.value)
                    original = base64.b64decode(event.get("originalPayload", ""))
                    if marker.encode() in original:
                        return event
        return None
    finally:
        consumer.close()


def _produce(infra, value: dict[str, object]) -> None:
    producer = RawProducer(
        bootstrap_servers=infra.kafka_brokers,
        value_serializer=lambda v: json.dumps(v).encode("utf-8"),
    )
    producer.send("submissions", value=value)
    producer.flush()
    producer.close()


class TestKafkaHealthCheck:
    """HashWorkerKafkaClient.health_check() returns True when broker is up."""

    def test_kafka_health_check(self, infra) -> None:
        client = HashWorkerKafkaClient(_kafka_config(infra, "hash-workers-test"))
        try:
            assert client.health_check() is True
        finally:
            client.close()


class TestFullKafkaFlow:
    """E2E: produce JOB_CREATED → worker processes → verify outputs."""

    def test_full_kafka_flow(self, infra) -> None:
        job_id = f"test-kafka-e2e-{uuid.uuid4().hex[:12]}"
        group = f"hash-workers-test-{job_id}"
        bucket = infra.submissions_bucket

        # 1. Create and upload test ZIP to MinIO: alice and carol are folders,
        #    bob (who copied alice) a ZIP inside the ZIP
        zip_bytes = _zip({
            "alice/main.cpp": CLASS["alice/main.cpp"],
            "alice/main_old.cpp": CLASS["alice/main_old.cpp"],
            "bob.zip": _zip({"main.cpp": CLASS["bob/main.cpp"], "stats.h": CLASS["bob/stats.h"]}),
            "carol/main.cpp": CLASS["carol/main.cpp"],
        })

        minio_client = Minio(
            infra.minio_endpoint, access_key=infra.minio_access_key,
            secret_key=infra.minio_secret_key, secure=False,
        )
        if not minio_client.bucket_exists(bucket):
            minio_client.make_bucket(bucket)

        zip_key = f"test-{job_id}.zip"
        minio_client.put_object(
            bucket, zip_key, io.BytesIO(zip_bytes), len(zip_bytes),
            content_type="application/zip",
        )

        # 2. Produce JOB_CREATED to submissions topic
        _start_group_at_end(infra, group)
        _produce(infra, {
            "jobId": job_id,
            "submissionZipKey": zip_key,
            "createdAt": "2026-01-01T00:00:00Z",
        })

        # 3. Start the kafka worker in a background thread
        client = HashWorkerKafkaClient(_kafka_config(infra, group, poll_timeout_ms=500))
        worker_thread = _start_worker(
            client, infra, WorkerConfig(bucket=bucket, reports_bucket=infra.reports_bucket),
        )

        # 4. Poll Redis until the hash stage hands off. alice and bob are
        #    flagged, so the job waits in AI_ANALYSIS for the ai-worker (which
        #    sets COMPLETE).
        r = redis_lib.from_url(infra.redis_url, decode_responses=True)
        deadline = time.time() + 30
        status = None
        status_data: dict[str, str] = {}
        while time.time() < deadline:
            status_data = r.hgetall(f"job:{job_id}:status")
            if status_data and status_data.get("status") in ("AI_ANALYSIS", "COMPLETE"):
                status = status_data["status"]
                break
            time.sleep(0.5)

        client.shutdown = True
        worker_thread.join(timeout=5)
        client.close()

        # 5. Assertions
        try:
            assert status in ("AI_ANALYSIS", "COMPLETE"), f"Hash stage did not finish: {status}"
            assert status_data["pairs_total"] == "1"
            assert status_data["total_submissions"] == "3"

            # Result JSON exists in MinIO
            response = minio_client.get_object(bucket, f"results/{job_id}.json")
            result_data = json.loads(response.read().decode("utf-8"))
            response.close()
            response.release_conn()
            assert result_data["jobId"] == job_id

            # Pair metadata for the API gateway, sources for the ai-worker
            pair_ids = r.lrange(f"job:{job_id}:pairs", 0, -1)
            assert len(pair_ids) == 1
            meta = r.hgetall(f"job:{job_id}:pair:{pair_ids[0]}")
            assert (meta["fileAName"], meta["fileBName"]) == ("alice", "bob")
            assert json.loads(meta["filesB"]) == ["main.cpp", "stats.h"]
            src = minio_client.get_object(infra.reports_bucket, f"extracted/{job_id}/bob")
            assert src.read().decode("utf-8").startswith("// ===== main.cpp =====\n")
            src.close()
            src.release_conn()

        finally:
            # Cleanup
            try:
                minio_client.remove_object(bucket, zip_key)
            except Exception:
                pass
            try:
                minio_client.remove_object(bucket, f"results/{job_id}.json")
            except Exception:
                pass
            try:
                for pair_id in r.lrange(f"job:{job_id}:pairs", 0, -1):
                    r.delete(f"job:{job_id}:pair:{pair_id}")
                r.delete(f"job:{job_id}:status", f"job:{job_id}:pairs")
                for name in ("alice", "bob"):
                    minio_client.remove_object(infra.reports_bucket, f"extracted/{job_id}/{name}")
            except Exception:
                pass


class TestDlqRoutingOnBadPayload:
    """Malformed payload routes to DLQ topic."""

    def test_dlq_routing_on_bad_payload(self, infra) -> None:
        marker = f"dlq-test-{uuid.uuid4().hex[:12]}"
        group = f"hash-workers-{marker}"

        # A payload without a jobId: the handler rejects it, no retries
        _start_group_at_end(infra, group)
        _produce(infra, {"bad": "payload", "marker": marker})

        client = HashWorkerKafkaClient(_kafka_config(infra, group, poll_timeout_ms=500))
        worker_thread = _start_worker(client, infra, WorkerConfig())
        try:
            # Joining a new group alone takes a few seconds (the broker's initial rebalance delay)
            event = _wait_for_dlq_event(infra, marker, timeout=30)
        finally:
            client.shutdown = True
            worker_thread.join(timeout=5)
            client.close()

        assert event is not None, "Bad payload was not routed to DLQ"
        assert "jobId" in str(event["error"])
        assert event["failedAt"]
