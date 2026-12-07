"""
Integration test for report_store.mark_pairs_done (the Lua completion script).

Needs a real Redis: REDIS_HOST / REDIS_PORT (default localhost:6380, where
docker compose publishes it). Fails, saying what to start, when it can't reach it.
Run with: pytest tests/integration/test_progress_tracking.py -v
"""
import json
import os
import uuid


import pytest
import redis

import report_store

pytestmark = pytest.mark.integration


@pytest.fixture
def r(monkeypatch):
    host = os.environ.get("REDIS_HOST", "localhost")
    port = int(os.environ.get("REDIS_PORT", "6380"))
    client = redis.Redis(host=host, port=port, decode_responses=True, socket_connect_timeout=3)
    try:
        client.ping()
    except redis.RedisError as exc:
        pytest.fail(
            f"integration tests need Redis from the docker compose stack; can't reach "
            f"{host}:{port} ({exc}). Start it with `make infra-up`, or run only the "
            "unit tests: pytest tests/unit",
            pytrace=False,
        )
    monkeypatch.setattr(report_store, "_redis", client)
    monkeypatch.setattr(report_store, "_mark_done_script", None)
    monkeypatch.setattr(report_store, "_fail_job_script", None)
    return client


@pytest.fixture
def job(r):
    job_id = f"test-ai-progress-{uuid.uuid4()}"
    yield job_id
    r.delete(f"job:{job_id}:status", f"job:{job_id}:ai_done")


def start_ai_analysis(r, job_id, total):
    r.hset(f"job:{job_id}:status", mapping={
        "job_id": job_id, "status": "AI_ANALYSIS", "progress": "70", "pairs_total": str(total),
    })


def test_progress_then_complete(r, job):
    start_ai_analysis(r, job, total=3)
    sub = r.pubsub()
    sub.subscribe(f"job:{job}:events")
    sub.get_message(timeout=1)  # subscribe confirmation

    assert report_store.mark_pairs_done(job, ["p1"]) == ("AI_ANALYSIS", 1, 3)
    status = r.hgetall(f"job:{job}:status")
    assert status["progress"] == "79"          # 70 + floor(29 * 1/3)
    assert status["pairs_done"] == "1"
    assert status["message"] == "AI analysis: 1/3 pairs analysed"

    event = json.loads(sub.get_message(timeout=1)["data"])
    assert event == {
        "jobId": job, "status": "AI_ANALYSIS", "progress": 79,
        "message": "AI analysis: 1/3 pairs analysed", "timestamp": status["updated_at"],
    }

    # Redelivered pair: not double-counted
    assert report_store.mark_pairs_done(job, ["p1"]) == ("AI_ANALYSIS", 1, 3)

    assert report_store.mark_pairs_done(job, ["p2", "p3"]) == ("COMPLETE", 3, 3)
    status = r.hgetall(f"job:{job}:status")
    assert (status["status"], status["progress"]) == ("COMPLETE", "100")
    assert r.ttl(f"job:{job}:status") > 0


def test_late_update_never_moves_complete_backwards(r, job):
    start_ai_analysis(r, job, total=1)
    assert report_store.mark_pairs_done(job, ["p1"])[0] == "COMPLETE"

    # A late/duplicate batch arrives after completion
    assert report_store.mark_pairs_done(job, ["p1"])[0] == "COMPLETE"
    assert r.hget(f"job:{job}:status", "progress") == "100"


def test_failed_job_is_left_alone(r, job):
    r.hset(f"job:{job}:status", mapping={"status": "FAILED", "progress": "0", "pairs_total": "2"})

    assert report_store.mark_pairs_done(job, ["p1", "p2"]) == ("FAILED", 2, 2)
    assert r.hget(f"job:{job}:status", "status") == "FAILED"


def test_done_pairs_lists_reported_pairs(r, job):
    start_ai_analysis(r, job, total=3)
    assert report_store.done_pairs(job) == set()
    report_store.mark_pairs_done(job, ["p1", "p2"])
    assert report_store.done_pairs(job) == {"p1", "p2"}


def test_given_up_job_is_failed_once(r, job):
    start_ai_analysis(r, job, total=2)
    sub = r.pubsub()
    sub.subscribe(f"job:{job}:events")
    sub.get_message(timeout=1)  # subscribe confirmation

    assert report_store.mark_job_failed(job, "AI analysis failed: MinIO down") is True
    status = r.hgetall(f"job:{job}:status")
    assert (status["status"], status["progress"]) == ("FAILED", "0")
    assert status["message"] == "AI analysis failed: MinIO down"
    event = json.loads(sub.get_message(timeout=1)["data"])
    assert (event["status"], event["message"]) == ("FAILED", "AI analysis failed: MinIO down")

    # A second batch of the same job giving up changes nothing
    assert report_store.mark_job_failed(job, "AI analysis failed: again") is False
    assert r.hget(f"job:{job}:status", "message") == "AI analysis failed: MinIO down"


def test_give_up_never_fails_a_completed_job(r, job):
    start_ai_analysis(r, job, total=1)
    report_store.mark_pairs_done(job, ["p1"])

    assert report_store.mark_job_failed(job, "AI analysis failed: late") is False
    assert r.hget(f"job:{job}:status", "status") == "COMPLETE"
