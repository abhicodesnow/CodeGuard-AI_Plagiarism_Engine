/**
 * Redis Pub/Sub → GraphQL subscriptions bridge.
 *
 * One pattern subscription per gateway process: every status event a worker
 * publishes on job:{jobId}:events goes to this process's job event bus,
 * where the jobStatusUpdated subscriptions of that job pick it up
 * (job-events.ts).
 */

import { Redis } from 'ioredis';
import { parseJobEvent, publishJobEvent } from './job-events.js';

const CHANNEL_PATTERN = 'job:*:events';

let _subscriber: Redis | null = null;

/** jobId of a job:{jobId}:events channel, or null for any other channel. */
export function jobIdFromChannel(channel: string): string | null {
  const match = /^job:(.+):events$/.exec(channel);
  return match ? match[1] : null;
}

export async function startRedisSubscriber(): Promise<void> {
  if (_subscriber) return;

  _subscriber = new Redis({
    host: process.env.REDIS_HOST ?? 'localhost',
    port: parseInt(process.env.REDIS_PORT ?? '6379', 10),
  });

  _subscriber.on('error', (err: Error) => {
    console.error('[redis-sub] Error:', err.message);
  });

  await _subscriber.psubscribe(CHANNEL_PATTERN);

  _subscriber.on('pmessage', (_pattern: string, channel: string, message: string) => {
    const jobId = jobIdFromChannel(channel);
    if (!jobId) return;
    // Pair-level events share the channel (the ai-worker publishes
    // eventSubtype REPORT_READY per stored report): not status updates.
    const event = parseJobEvent(jobId, message);
    if (!event) return;
    publishJobEvent(event);
    console.log(`[redis-sub] Event | job=${jobId} | status=${event.status} | progress=${event.progress}`);
  });

  console.log(`[redis-sub] Subscribed to pattern: ${CHANNEL_PATTERN}`);
}

export function stopRedisSubscriber(): void {
  _subscriber?.disconnect();
  _subscriber = null;
}
