"""
Unit tests for the ai-worker consumer (kafka_client.PairConsumer).

No broker: a fake consumer hands out messages and records commits.

What they pin down:
- every batch runs on ONE event loop (asyncio primitives and the LLM HTTP
  client bind to the loop they are first used on);
- the committed position never passes a message that is still in flight, even
  when two jobs' pairs interleave on one partition and finish out of order;
- the consumer keeps polling while a long batch runs, and buffers what it gets;
- malformed messages and batches that are given up on go to the DLQ, fail the
  job and are committed, so they can't wedge the partition.
"""
import asyncio
import json
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest
from confluent_kafka import KafkaException, TopicPartition

import kafka_client
from kafka_client import OffsetTracker, PairConsumer, PermanentFailure

TOPIC = "suspicious-pairs"


class FakeMessage:
    def __init__(self, offset, value, partition=0):
        self._offset, self._partition = offset, partition
        self._value = value if isinstance(value, bytes) else json.dumps(value).encode()

    def topic(self): return TOPIC
    def partition(self): return self._partition
    def offset(self): return self._offset
    def value(self): return self._value
    def key(self): return None
    def error(self): return None


def pair_msg(offset, job, pair_id=None, partition=0):
    return FakeMessage(offset, {"jobId": job, "pairId": pair_id or f"{job}-{offset}"}, partition)


class FakeConsumer:
    """Returns queued messages from poll(); records commits as (partition, offset)."""

    def __init__(self, messages=()):
        self.queue = list(messages)
        self.polls = 0
        self.commits: list[tuple[int, int]] = []
        self.fail_commits = 0
        self.on_revoke = None

    def subscribe(self, topics, on_revoke=None):
        self.on_revoke = on_revoke

    def poll(self, timeout=None):
        self.polls += 1
        return self.queue.pop(0) if self.queue else None

    def commit(self, offsets=None, asynchronous=True):
        assert asynchronous is False
        if self.fail_commits:
            self.fail_commits -= 1
            raise KafkaException("group is rebalancing")
        self.commits.extend((tp.partition, tp.offset) for tp in offsets)
        return offsets


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(kafka_client, "_INITIAL_BACKOFF", 0.0)
    monkeypatch.setattr(kafka_client, "_MAX_RETRIES", 3)


def make(consumer, handler, loop, **kwargs):
    kwargs.setdefault("batch_window", 3600.0)       # flush only when the test says so
    kwargs.setdefault("keepalive_seconds", 0.01)
    dlq = MagicMock()
    dlq.flush.return_value = 0                      # everything delivered
    return PairConsumer(consumer, dlq, handler, loop, **kwargs)


def ingest_all(pc):
    while pc.consumer.queue:
        pc.poll(0)


def recording_handler():
    seen: list[list[str]] = []

    async def handler(payloads):
        seen.append([p["pairId"] for p in payloads])

    return handler, seen


# ── Event loop ───────────────────────────────────────────────────────────────

def _contended_semaphore_handler():
    sem = asyncio.Semaphore(1)   # created once, like the analyst's semaphore

    async def handler(payloads):
        async def use():
            async with sem:
                await asyncio.sleep(0)
        await asyncio.gather(*(use() for _ in range(3)))   # contention binds sem to the loop

    return handler


def test_batches_share_one_event_loop(loop):
    pc = make(FakeConsumer([pair_msg(0, "a"), pair_msg(1, "b")]), _contended_semaphore_handler(), loop)
    ingest_all(pc)
    pc.flush("a")
    pc.flush("b")

    pc.dlq_producer.produce.assert_not_called()
    assert pc.consumer.commits == [(0, 1), (0, 2)]


def test_fresh_loop_per_batch_breaks_shared_primitives():
    """Documents why one loop is shared: a second loop can't use the semaphore."""
    handler = _contended_semaphore_handler()
    loops = [asyncio.new_event_loop(), asyncio.new_event_loop()]
    try:
        first = make(FakeConsumer([pair_msg(0, "a")]), handler, loops[0])
        ingest_all(first)
        first.flush("a")
        second = make(FakeConsumer([pair_msg(1, "b")]), handler, loops[1])
        ingest_all(second)
        second.flush("b")
    finally:
        for lp in loops:
            lp.close()

    first.dlq_producer.produce.assert_not_called()
    assert second.dlq_producer.produce.call_count == 1   # every retry failed


# ── Offsets ──────────────────────────────────────────────────────────────────

class TestOffsetTracker:
    def test_position_stops_at_the_oldest_message_in_flight(self):
        t = OffsetTracker()
        for offset in (10, 11, 12):
            t.add(TOPIC, 0, offset)
        t.done(TOPIC, 0, 11)
        t.done(TOPIC, 0, 12)
        assert t.committable() == []              # 10 is still running
        t.done(TOPIC, 0, 10)
        assert t.committable() == [(TOPIC, 0, 13)]

    def test_committed_position_is_not_offered_again(self):
        t = OffsetTracker()
        t.add(TOPIC, 0, 5)
        t.done(TOPIC, 0, 5)
        t.committed(TOPIC, 0, 6)
        assert t.committable() == []

    def test_partitions_are_independent(self):
        t = OffsetTracker()
        t.add(TOPIC, 0, 0)
        t.add(TOPIC, 1, 0)
        t.done(TOPIC, 1, 0)
        assert t.committable() == [(TOPIC, 1, 1)]

    def test_forgotten_partition_is_ignored(self):
        t = OffsetTracker()
        t.add(TOPIC, 0, 0)
        t.forget(TOPIC, 0)
        t.done(TOPIC, 0, 0)
        assert t.committable() == []


def test_interleaved_jobs_commit_only_below_the_unfinished_one(loop):
    # a@0  b@1  a@2: finishing b must not commit a's first pair
    handler, seen = recording_handler()
    pc = make(FakeConsumer([pair_msg(0, "a"), pair_msg(1, "b"), pair_msg(2, "a")]), handler, loop)
    ingest_all(pc)

    pc.flush("b")
    assert pc.consumer.commits == []              # a@0 is still in flight
    pc.flush("a")
    assert pc.consumer.commits == [(0, 3)]
    assert seen == [["b-1"], ["a-0", "a-2"]]


def test_failed_commit_is_retried_by_the_next_one(loop):
    handler, _ = recording_handler()
    consumer = FakeConsumer([pair_msg(0, "a"), pair_msg(1, "b")])
    consumer.fail_commits = 1
    pc = make(consumer, handler, loop)
    ingest_all(pc)

    pc.flush("a")                                 # commit raises: logged, not fatal
    assert consumer.commits == []
    pc.flush("b")
    assert consumer.commits == [(0, 2)]


# ── Long batches ─────────────────────────────────────────────────────────────

def test_consumer_keeps_polling_while_a_batch_runs(loop):
    consumer = FakeConsumer([pair_msg(0, "a")])

    async def slow_handler(payloads):
        if payloads[0]["jobId"] == "a":
            consumer.queue.append(pair_msg(1, "b"))     # arrives mid-batch
            await asyncio.sleep(0.1)

    pc = make(consumer, slow_handler, loop)
    ingest_all(pc)
    polls_before = consumer.polls
    pc.flush("a")

    assert consumer.polls - polls_before >= 3           # kept polling (keepalive)
    assert [m.offset() for m, _ in pc.batches["b"]] == [1]   # buffered, not lost
    assert consumer.commits == [(0, 1)]                 # b@1 is not committed yet
    pc.flush("b")
    assert consumer.commits == [(0, 1), (0, 2)]


def test_batch_window_and_size_cap(loop):
    handler, seen = recording_handler()
    pc = make(FakeConsumer([pair_msg(i, "a") for i in range(3)]), handler, loop, max_batch=3)
    ingest_all(pc)
    pc.flush_due()
    assert seen == [["a-0", "a-1", "a-2"]]              # hit the cap

    pc = make(FakeConsumer([pair_msg(0, "b")]), handler, loop, batch_window=0.0)
    ingest_all(pc)
    pc.flush_due()
    assert seen[-1] == ["b-0"]                          # window expired


# ── Failures ─────────────────────────────────────────────────────────────────

def test_undecodable_message_goes_to_dlq_and_is_committed(loop):
    handler, seen = recording_handler()
    pc = make(FakeConsumer([pair_msg(0, "a"), FakeMessage(1, b"\xff not json")]), handler, loop)
    ingest_all(pc)

    assert pc.dlq_producer.produce.call_count == 1
    assert pc.consumer.commits == []                    # a@0 is still in flight
    pc.flush("a")
    assert seen == [["a-0"]]
    assert pc.consumer.commits == [(0, 2)]              # past the bad message too


def test_given_up_batch_goes_to_dlq_fails_the_job_and_is_committed(loop):
    attempts = []

    async def broken(payloads):
        attempts.append(1)
        raise OSError("MinIO down")

    given_up = []
    pc = make(
        FakeConsumer([pair_msg(0, "a"), pair_msg(1, "a")]), broken, loop,
        on_give_up=lambda job, reason: given_up.append((job, reason)),
    )
    ingest_all(pc)
    pc.flush("a")

    assert len(attempts) == 3                           # _MAX_RETRIES
    assert pc.dlq_producer.produce.call_count == 2      # one per message
    pc.dlq_producer.flush.assert_called_once()          # delivered before the commit
    assert given_up == [("a", "MinIO down")]
    assert pc.consumer.commits == [(0, 2)]


def test_permanent_failure_is_not_retried(loop):
    attempts = []

    async def handler(payloads):
        attempts.append(1)
        raise PermanentFailure("no usable pairs")

    pc = make(FakeConsumer([pair_msg(0, "a")]), handler, loop)
    ingest_all(pc)
    pc.flush("a")

    assert len(attempts) == 1
    assert pc.dlq_producer.produce.call_count == 1
    assert pc.consumer.commits == [(0, 1)]


# ── Rebalance and shutdown ───────────────────────────────────────────────────

def test_revoked_partition_drops_its_pending_pairs(loop):
    handler, seen = recording_handler()
    consumer = FakeConsumer([
        pair_msg(0, "a", partition=0), pair_msg(0, "b", partition=1), pair_msg(1, "a", partition=1),
    ])
    pc = make(consumer, handler, loop)
    ingest_all(pc)

    pc._on_revoke(consumer, [TopicPartition(TOPIC, 0)])
    assert [m.partition() for m, _ in pc.batches["a"]] == [1]
    pc.flush("a")
    pc.flush("b")
    assert seen == [["a-1"], ["b-0"]]
    assert consumer.commits == [(1, 2)]                 # nothing for the revoked partition


def test_shutdown_flushes_pending_batches(loop):
    handler, seen = recording_handler()
    consumer = FakeConsumer([pair_msg(0, "a"), pair_msg(1, "b")])
    pc = make(consumer, handler, loop)

    def poll(timeout=None):
        msg = FakeConsumer.poll(consumer, timeout)
        if msg is None:
            pc.shutdown = True                          # e.g. SIGTERM once drained
        return msg

    consumer.poll = poll
    pc.run()

    assert sorted(seen) == [["a-0"], ["b-1"]]
    assert consumer.commits[-1] == (0, 2)
