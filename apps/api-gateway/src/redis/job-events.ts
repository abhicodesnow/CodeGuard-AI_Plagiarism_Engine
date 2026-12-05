/**
 * Live job status events for the jobStatusUpdated subscription.
 *
 * Workers publish status events on the Redis channel job:{jobId}:events.
 * Each gateway process holds one pattern subscription (subscriber.ts) that
 * feeds them into an in-process bus keyed by jobId; every GraphQL
 * subscription listens on the bus for its own job only. (Going through
 * Redis a second time, as graphql-redis-subscriptions did, delivered every
 * event once per gateway replica.)
 *
 * A subscription:
 *   1. starts listening, then reads the job's current status from Redis, so
 *      no event can fall in between;
 *   2. sends the current status first: a late subscriber still learns where
 *      the job is, and one for a finished job ends at once;
 *   3. then sends live events, skipping repeats and events older than the
 *      status it started from (published before the read, delivered after);
 *   4. completes after COMPLETE or FAILED.
 */

import { EventEmitter } from 'node:events';
import { GraphQLError } from 'graphql';

export interface JobStatusEvent {
  jobId: string;
  status: string;
  progress: number;
  message: string;
  timestamp: string;
}

export const TERMINAL_STATUSES: ReadonlySet<string> = new Set(['COMPLETE', 'FAILED']);

const bus = new EventEmitter();
bus.setMaxListeners(0);   // one listener per open subscription

export function jobEventBus(): EventEmitter {
  return bus;
}

/** Hand an event to the subscriptions of its job in this process. */
export function publishJobEvent(event: JobStatusEvent, target: EventEmitter = bus): void {
  target.emit(event.jobId, event);
}

/**
 * The status event in a message from job:{jobId}:events, or null if the
 * message is something else (pair-level REPORT_READY events, bad JSON).
 */
export function parseJobEvent(jobId: string, message: string): JobStatusEvent | null {
  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(message);
  } catch {
    return null;
  }
  if (!payload || typeof payload !== 'object' || payload['eventSubtype']) return null;
  const status = payload['status'];
  const progress = Number(payload['progress']);
  if (typeof status !== 'string' || !Number.isFinite(progress) || progress < 0) return null;
  return {
    jobId,
    status,
    progress: Math.round(progress),
    message: typeof payload['message'] === 'string' ? payload['message'] : '',
    timestamp: typeof payload['timestamp'] === 'string' ? payload['timestamp'] : new Date().toISOString(),
  };
}

const sameEvent = (a: JobStatusEvent, b: JobStatusEvent) =>
  a.status === b.status && a.progress === b.progress && a.message === b.message;

type Waiter = {
  resolve: (r: IteratorResult<JobStatusEvent>) => void;
  reject: (e: unknown) => void;
};

/**
 * Status events of one job, as an async iterator for graphql-ws.
 *
 * Not an async generator on purpose: a generator waiting for the next event
 * cannot be stopped until that event comes, so an abandoned subscription to
 * a quiet job would keep its listener forever. return() here takes effect
 * at once.
 */
export class JobStatusStream implements AsyncIterableIterator<JobStatusEvent> {
  private readonly listener = (event: JobStatusEvent) => this.receive(event);
  private early: JobStatusEvent[] | null = [];   // live events before start()
  private start_: JobStatusEvent | null = null;  // the status the stream started from
  private synced = false;                        // a live event newer than start_ was seen
  private last: JobStatusEvent | null = null;
  private readonly pending: JobStatusEvent[] = [];
  private waiter: Waiter | null = null;
  private ended = false;                         // terminal status delivered to pending
  private closed = false;

  constructor(
    private readonly jobId: string,
    private readonly source: EventEmitter = bus,
  ) {
    source.on(jobId, this.listener);
  }

  /** Begin with the job's current status; buffered live events follow. */
  start(current: JobStatusEvent): void {
    this.start_ = current;
    this.deliver(current);
    const early = this.early ?? [];
    this.early = null;
    for (const event of early) this.accept(event);
  }

  private receive(event: JobStatusEvent): void {
    if (this.closed) return;
    if (this.early) this.early.push(event);
    else this.accept(event);
  }

  private accept(event: JobStatusEvent): void {
    if (this.ended || this.closed) return;
    const terminal = TERMINAL_STATUSES.has(event.status);
    if (!this.synced && this.start_ && !terminal) {
      if (event.progress < this.start_.progress || sameEvent(event, this.start_)) return;   // stale
      this.synced = true;
    }
    if (this.last && sameEvent(event, this.last)) return;
    this.deliver(event);
  }

  private deliver(event: JobStatusEvent): void {
    this.last = event;
    if (TERMINAL_STATUSES.has(event.status)) {
      this.ended = true;
      this.source.off(this.jobId, this.listener);
    }
    if (this.waiter) {
      const { resolve } = this.waiter;
      this.waiter = null;
      resolve({ value: event, done: false });
    } else {
      this.pending.push(event);
    }
  }

  next(): Promise<IteratorResult<JobStatusEvent>> {
    const event = this.pending.shift();
    if (event) return Promise.resolve({ value: event, done: false });
    if (this.ended || this.closed) {
      this.close();
      return Promise.resolve({ value: undefined, done: true });
    }
    return new Promise((resolve, reject) => { this.waiter = { resolve, reject }; });
  }

  return(): Promise<IteratorResult<JobStatusEvent>> {
    this.close();
    return Promise.resolve({ value: undefined, done: true });
  }

  throw(error?: unknown): Promise<IteratorResult<JobStatusEvent>> {
    this.close();
    return Promise.reject(error);
  }

  [Symbol.asyncIterator](): AsyncIterableIterator<JobStatusEvent> {
    return this;
  }

  /** Whether this stream still listens on the bus (for tests). */
  get listening(): boolean {
    return this.source.listeners(this.jobId).includes(this.listener);
  }

  private close(): void {
    if (this.closed) return;
    this.closed = true;
    this.source.off(this.jobId, this.listener);
    this.pending.length = 0;
    if (this.waiter) {
      const { resolve } = this.waiter;
      this.waiter = null;
      resolve({ value: undefined, done: true });
    }
  }
}

/**
 * Open a status stream for *jobId*.
 *
 * @param read  reads the job's current status (null if the job is unknown)
 * @throws GraphQLError NOT_FOUND if the job does not exist (or expired)
 */
export async function subscribeToJobStatus(
  jobId: string,
  read: (jobId: string) => Promise<JobStatusEvent | null>,
  source: EventEmitter = bus,
): Promise<JobStatusStream> {
  const stream = new JobStatusStream(jobId, source);   // listen before reading
  let current: JobStatusEvent | null;
  try {
    current = await read(jobId);
  } catch (err) {
    await stream.return();
    throw err;
  }
  if (!current) {
    await stream.return();
    throw new GraphQLError(`Job ${jobId} not found (it may have expired)`, {
      extensions: { code: 'NOT_FOUND' },
    });
  }
  stream.start(current);
  return stream;
}
