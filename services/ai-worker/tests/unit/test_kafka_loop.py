"""
Regression test: the ai-worker consumer runs every batch on ONE event loop.

asyncio primitives (and the LLM HTTP client) bind to the loop they are first
used on; running each batch with a fresh asyncio.run() made the second batch
fail with "is bound to a different event loop".
"""
import asyncio
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import kafka_client
from kafka_client import _flush_job_batch


def _contended_semaphore_handler():
    sem = asyncio.Semaphore(1)   # created once, like the analyst's semaphore

    async def handler(payloads):
        async def use():
            async with sem:
                await asyncio.sleep(0)
        await asyncio.gather(*(use() for _ in range(3)))   # contention binds sem to the loop

    return handler


def _flush_twice(loop, monkeypatch):
    monkeypatch.setattr(kafka_client.time, "sleep", lambda s: None)  # no retry backoff
    handler = _contended_semaphore_handler()
    consumer, dlq = MagicMock(), MagicMock()
    for _ in range(2):
        batches = {"job": [(MagicMock(), {"jobId": "job"})]}
        _flush_job_batch("job", batches, consumer, dlq, handler, loop)
    return consumer, dlq


def test_batches_share_one_event_loop(monkeypatch):
    loop = asyncio.new_event_loop()
    try:
        consumer, dlq = _flush_twice(loop, monkeypatch)
    finally:
        loop.close()

    assert consumer.commit.call_count == 2
    dlq.produce.assert_not_called()


def test_fresh_loop_per_batch_breaks_shared_primitives(monkeypatch):
    """Documents why the shared loop is needed (the old behaviour)."""
    consumer, dlq = _flush_twice(None, monkeypatch)

    # The second batch fails every retry and ends up in the DLQ
    assert dlq.produce.call_count == 1
