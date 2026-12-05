# services/ai-worker/kafka_client.py
"""
AI Worker Kafka Consumer.

Key design decisions vs hash-worker kafka_client.py:
┌─────────────────────┬──────────────────────┬─────────────────────────────┐
│ Dimension           │ Hash Worker          │ AI Worker                   │
├─────────────────────┼──────────────────────┼─────────────────────────────┤
│ Consumer group      │ hash-workers         │ ai-workers                  │
│ Source topic        │ submissions          │ suspicious-pairs            │
│ Message size        │ ~metadata only       │ ~1 KB (sources are in MinIO)│
│ Handler runtime     │ Minutes (CPU)        │ 5–30s per LLM call          │
│ Handler type        │ Sync                 │ Async (one event loop)      │
│ Parallelism         │ Sequential           │ asyncio.gather within batch │
└─────────────────────┴──────────────────────┴─────────────────────────────┘

Batch accumulation strategy:
- Pairs for the same jobId arrive in a burst (the hash-worker produces all of
  a job's pairs at once, keyed by jobId, so they share a partition).
- We accumulate all pairs for a job for BATCH_WINDOW_SECONDS after the last
  pair for that job, then flush the batch to the async handler.
- This enables transitive closure deduplication: the handler sees ALL pairs
  for a job simultaneously and can collapse cheating rings before firing LLM calls.
- Trade-off: 2s added latency per job vs dramatically reduced LLM cost.

Delivery guarantees (at-least-once, nothing skipped):
- Offsets are committed manually, only after a batch's reports are stored (or
  the batch was dead-lettered).
- A Kafka commit is a *position*: committing offset N marks every earlier
  message of the partition as consumed. Batches finish in job order, not
  offset order (two jobs' pairs can interleave on one partition), so the
  position committed is the lowest offset still in flight (OffsetTracker).
  Finishing job B can never commit job A's unprocessed pairs.
- While a batch runs, the consumer keeps polling every second. That keeps it
  inside max.poll.interval.ms however long the LLM calls take; otherwise the
  broker would hand its partitions to another member mid-batch, and the
  batch would be redone from scratch, forever, if it always takes that long.
- Redelivered pairs are harmless: the handler skips pairs that already have a
  report, and job completion counts each pair once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import signal
import time
from collections import defaultdict
from typing import Any, Awaitable, Callable, Coroutine

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition

logger = logging.getLogger("codeguard.ai-kafka")

# ── Config ────────────────────────────────────────────────────────────────────
_TOPIC           = "suspicious-pairs"
_DLQ_TOPIC       = "dead-letter"
_MAX_RETRIES     = 5
_INITIAL_BACKOFF = 1.0
_BACKOFF_MULT    = 2.0
_MAX_BACKOFF     = 60.0

# Seconds to wait after last pair for a job before flushing the batch.
# Pairs for one job arrive in a burst. 2s catches stragglers.
_BATCH_WINDOW_SECONDS = float(os.environ.get("AI_BATCH_WINDOW_SECONDS", "2.0"))

# Max pairs per job before force-flushing (memory safety for massive batches)
_MAX_BATCH_SIZE = int(os.environ.get("AI_MAX_BATCH_SIZE", "500"))

# How often the consumer polls (heartbeat, rebalance, buffering) while a batch runs
_KEEPALIVE_SECONDS = 1.0

# Async batch handler: receives all pair payloads for one job
AsyncBatchHandler = Callable[[list[dict[str, Any]]], Awaitable[None]]
# Called with (jobId, reason) when a job's batch is dead-lettered
GiveUpHook = Callable[[str, str], None]


class PermanentFailure(Exception):
    """
    Raise inside the async handler to skip retries and route directly to DLQ.
    Use for unrecoverable errors (e.g. corrupt payload schema).
    """
    pass


def _get_brokers() -> str:
    return os.environ.get("KAFKA_BROKERS", "localhost:9092")


def _make_consumer() -> Consumer:
    """
    Configure the AI worker Kafka consumer.

    max.poll.interval.ms = 300s: the consumer polls every second while a batch
        runs (PairConsumer._with_keepalive), so long LLM batches stay well inside it.

    fetch.max.bytes = 5MB: generous for pair events (sources live in MinIO).
    """
    return Consumer({
        "bootstrap.servers":         _get_brokers(),
        "group.id":                  "ai-workers",
        "auto.offset.reset":         "earliest",
        "enable.auto.commit":        False,         # Manual commit — at-least-once
        "max.poll.interval.ms":      300_000,       # 5 minutes
        "session.timeout.ms":        45_000,
        "heartbeat.interval.ms":     15_000,
        "fetch.max.bytes":           5_242_880,     # 5MB
        "max.partition.fetch.bytes": 5_242_880,
    })


def _make_dlq_producer() -> Producer:
    return Producer({
        "bootstrap.servers": _get_brokers(),
        "enable.idempotence": True,
        "compression.type":   "gzip",
        "acks":               "all",
    })


class OffsetTracker:
    """Which offset each partition may safely commit.

    ``add`` every message when it is received and ``done`` it once it has been
    handled. The committable position of a partition is its lowest offset
    still in flight, or one past the highest offset seen if nothing is.
    """

    def __init__(self) -> None:
        self._in_flight: dict[tuple[str, int], set[int]] = defaultdict(set)
        self._next: dict[tuple[str, int], int] = {}        # highest offset seen + 1
        self._committed: dict[tuple[str, int], int] = {}

    def add(self, topic: str, partition: int, offset: int) -> None:
        tp = (topic, partition)
        # The first offset received is where the group resumed from: it is
        # committed already (or needs no commit), so don't offer it again.
        self._committed.setdefault(tp, offset)
        self._in_flight[tp].add(offset)
        self._next[tp] = max(self._next.get(tp, 0), offset + 1)

    def done(self, topic: str, partition: int, offset: int) -> None:
        tp = (topic, partition)
        if tp in self._next:              # ignore partitions forgotten on revoke
            self._in_flight[tp].discard(offset)

    def committable(self) -> list[tuple[str, int, int]]:
        """(topic, partition, position) for every partition whose safe
        position moved past what was last committed."""
        out = []
        for tp, nxt in self._next.items():
            in_flight = self._in_flight.get(tp)
            position = min(in_flight) if in_flight else nxt
            if position > self._committed.get(tp, -1):
                out.append((tp[0], tp[1], position))
        return out

    def committed(self, topic: str, partition: int, position: int) -> None:
        self._committed[(topic, partition)] = position

    def forget(self, topic: str, partition: int) -> None:
        """Drop a revoked partition: whoever owns it next resumes from the
        last committed position."""
        tp = (topic, partition)
        self._in_flight.pop(tp, None)
        self._next.pop(tp, None)
        self._committed.pop(tp, None)


class PairConsumer:
    """Batches suspicious pairs per job and runs the handler on each batch."""

    def __init__(
        self,
        consumer: Consumer,
        dlq_producer: Producer,
        handler: AsyncBatchHandler,
        loop: asyncio.AbstractEventLoop,
        *,
        on_give_up: GiveUpHook | None = None,
        batch_window: float = _BATCH_WINDOW_SECONDS,
        max_batch: int = _MAX_BATCH_SIZE,
        keepalive_seconds: float = _KEEPALIVE_SECONDS,
    ) -> None:
        self.consumer = consumer
        self.dlq_producer = dlq_producer
        self.handler = handler
        self.loop = loop
        self.on_give_up = on_give_up
        self.batch_window = batch_window
        self.max_batch = max_batch
        self.keepalive_seconds = keepalive_seconds
        self.tracker = OffsetTracker()
        # jobId → [(message, payload)], and monotonic time of the job's last message
        self.batches: dict[str, list[tuple[Message, dict[str, Any]]]] = defaultdict(list)
        self.last_seen: dict[str, float] = {}
        self.shutdown = False

    # ── Main loop ────────────────────────────────────────────────────────────

    def run(self) -> None:
        """Consume until ``shutdown`` is set, then flush what is pending."""
        self.consumer.subscribe([_TOPIC], on_revoke=self._on_revoke)
        try:
            while not self.shutdown:
                self.poll(0.5)
                self.flush_due()
        finally:
            for job_id in list(self.batches):
                logger.info(
                    "Shutdown flush: job=%s (%d pairs)", job_id, len(self.batches[job_id]),
                )
                self.flush(job_id)

    def poll(self, timeout: float) -> None:
        """Poll once and file the message (if any) into its job's batch."""
        msg: Message | None = self.consumer.poll(timeout=timeout)
        if msg is None:
            return
        if msg.error():
            _handle_kafka_error(msg)
            return

        self.tracker.add(msg.topic(), msg.partition(), msg.offset())
        payload = _decode_message(msg)
        if payload is None:
            self._dead_letter([msg], "message is not a JSON object", 1)
            self._finish([msg])
            return

        job_id = str(payload.get("jobId", "unknown"))
        self.batches[job_id].append((msg, payload))
        self.last_seen[job_id] = time.monotonic()

    def flush_due(self) -> None:
        """Flush every batch whose window expired or that hit the size cap."""
        now = time.monotonic()
        for job_id in list(self.batches):
            items = self.batches.get(job_id)
            if not items:
                continue
            if len(items) >= self.max_batch:
                logger.warning(
                    "Force-flush: job=%s hit max batch size (%d pairs)", job_id, self.max_batch,
                )
                self.flush(job_id)
            elif now - self.last_seen.get(job_id, now) >= self.batch_window:
                self.flush(job_id)

    # ── One batch ────────────────────────────────────────────────────────────

    def flush(self, job_id: str) -> None:
        """Process all pending messages of one job, then commit what is safe.

        On success the offsets are committed. On PermanentFailure, or once the
        retries are exhausted, the messages go to the DLQ, the job is reported
        through ``on_give_up``, and the offsets are committed.
        """
        items = self.batches.pop(job_id, [])
        self.last_seen.pop(job_id, None)
        if not items:
            return
        messages = [msg for msg, _ in items]
        payloads = [p for _, p in items]
        logger.info("Flushing batch | job=%s | pairs=%d", job_id, len(payloads))

        error, attempts = self.loop.run_until_complete(
            self._with_keepalive(self._handle_with_retries(job_id, payloads)),
        )
        if error is None:
            logger.info("Batch done | job=%s | pairs=%d", job_id, len(payloads))
        else:
            logger.error(
                "Giving up on job=%s after %d attempt(s) — routing %d pairs to DLQ: %s",
                job_id, attempts, len(messages), error,
            )
            self._dead_letter(messages, error, attempts)
            if self.on_give_up is not None:
                try:
                    self.on_give_up(job_id, error)
                except Exception as exc:  # noqa: BLE001 — best effort
                    logger.warning("on_give_up failed for job=%s: %s", job_id, exc)
        self._finish(messages)

    async def _handle_with_retries(
        self, job_id: str, payloads: list[dict[str, Any]],
    ) -> tuple[str | None, int]:
        """(None, attempts) on success, else (error, attempts)."""
        backoff = _INITIAL_BACKOFF
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                await self.handler(payloads)
                return None, attempt
            except PermanentFailure as exc:
                return f"permanent failure: {exc}", attempt
            except Exception as exc:  # noqa: BLE001
                if attempt == _MAX_RETRIES:
                    return str(exc), attempt
                jitter = backoff * (0.5 + random.random())
                logger.warning(
                    "Attempt %d/%d failed for job=%s — retrying in %.2fs: %s",
                    attempt, _MAX_RETRIES, job_id, jitter, exc,
                )
                await asyncio.sleep(jitter)
                backoff = min(backoff * _BACKOFF_MULT, _MAX_BACKOFF)
        return "unreachable", _MAX_RETRIES

    async def _with_keepalive(self, work: Coroutine[Any, Any, Any]) -> Any:
        """Run *work* while polling the consumer every ``keepalive_seconds``.

        Each poll resets max.poll.interval.ms and serves rebalance callbacks;
        messages it returns are buffered into their batches for later.
        """
        task = asyncio.ensure_future(work)
        while True:
            done, _ = await asyncio.wait({task}, timeout=self.keepalive_seconds)
            if done:
                return task.result()
            self.poll(0)

    def _dead_letter(self, messages: list[Message], error: str, attempts: int) -> None:
        """Send *messages* to the DLQ and wait (bounded) until they are
        delivered: their offsets are committed right after."""
        for msg in messages:
            _send_to_dlq(self.dlq_producer, msg, error, attempts)
        remaining = self.dlq_producer.flush(10)
        if remaining:
            logger.error("%d dead-letter message(s) not confirmed by Kafka", remaining)

    def _finish(self, messages: list[Message]) -> None:
        for msg in messages:
            self.tracker.done(msg.topic(), msg.partition(), msg.offset())
        self.commit()

    def commit(self) -> None:
        """Commit every partition's safe position. A failed commit (e.g. the
        partition was just revoked) is logged: the messages come back."""
        for topic, partition, position in self.tracker.committable():
            try:
                result = self.consumer.commit(
                    offsets=[TopicPartition(topic, partition, position)], asynchronous=False,
                )
            except KafkaException as exc:
                error: object = exc
            else:
                error = next((tp.error for tp in result or [] if tp.error is not None), None)
            if error is None:
                self.tracker.committed(topic, partition, position)
            else:
                logger.warning(
                    "Commit failed for %s[%d]@%d (%s) — those pairs will be redelivered",
                    topic, partition, position, error,
                )

    def _on_revoke(self, consumer: Consumer, partitions: list[TopicPartition]) -> None:
        """Commit what is safe, then drop pending batches of the revoked
        partitions: their next owner re-reads them from the committed position."""
        self.commit()
        revoked = {(tp.topic, tp.partition) for tp in partitions}
        for job_id in list(self.batches):
            kept = [
                (m, p) for m, p in self.batches[job_id] if (m.topic(), m.partition()) not in revoked
            ]
            if kept:
                self.batches[job_id] = kept
            else:
                self.batches.pop(job_id, None)
                self.last_seen.pop(job_id, None)
        for topic, partition in revoked:
            self.tracker.forget(topic, partition)
        logger.info("Partitions revoked: %s", sorted(revoked))


def run_consumer_loop(handler: AsyncBatchHandler, on_give_up: GiveUpHook | None = None) -> None:
    """
    Production consumer loop for the AI worker.

    Blocking — runs until SIGTERM/SIGINT, then flushes pending batches.
    """
    # One event loop for the whole process. The handler's async resources
    # (LLM HTTP client, semaphore, rate limiter) bind to the loop they are
    # first used on, so a fresh asyncio.run() per batch would break them
    # from the second batch on.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    consumer     = _make_consumer()
    dlq_producer = _make_dlq_producer()
    pairs = PairConsumer(consumer, dlq_producer, handler, loop, on_give_up=on_give_up)

    def _handle_signal(sig: int, frame: object) -> None:
        logger.info("Signal %d received — flushing pending batches before exit...", sig)
        pairs.shutdown = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT,  _handle_signal)

    logger.info(
        "AI worker consumer started | group=ai-workers | topic=%s | batch_window=%.1fs | max_batch=%d",
        _TOPIC, _BATCH_WINDOW_SECONDS, _MAX_BATCH_SIZE,
    )
    try:
        pairs.run()
    finally:
        consumer.close()
        dlq_producer.flush(timeout=10)
        loop.close()
        logger.info("AI worker consumer shut down cleanly")


# ── Internal helpers ──────────────────────────────────────────────────────────

def _decode_message(msg: Message) -> dict[str, Any] | None:
    """Decode Kafka message value as a JSON object. Returns None on malformed input."""
    try:
        raw = msg.value()
        if raw is None:
            return None
        decoded = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as e:
        logger.error(
            "Malformed JSON at %s/%d/offset=%s: %s",
            msg.topic(), msg.partition(), msg.offset(), e,
        )
        return None
    return decoded if isinstance(decoded, dict) else None


def _send_to_dlq(
    producer: Producer,
    msg: Message,
    error: str,
    attempt: int,
) -> None:
    """Route a failed message to the dead-letter topic with diagnostic headers."""
    producer.produce(
        topic=_DLQ_TOPIC,
        value=msg.value(),
        key=msg.key(),
        headers={
            "original-topic":     msg.topic() or _TOPIC,
            "original-partition": str(msg.partition()),
            "original-offset":    str(msg.offset()),
            "failure-reason":     error[:500],
            "failed-attempts":    str(attempt),
            "failed-at":          str(int(time.time())),
            "worker":             "ai-worker",
        },
    )
    producer.poll(0)
    logger.warning("Routed message to DLQ | error=%s", error[:200])


def _handle_kafka_error(msg: Message) -> None:
    """Log Kafka consumer errors, ignoring normal PARTITION_EOF."""
    err = msg.error()
    if err.code() == KafkaError._PARTITION_EOF:
        return   # Normal — reached end of partition
    logger.error("Kafka consumer error: %s", err)
