/**
 * jobStatusUpdated: current status first, then live events, until COMPLETE/FAILED.
 */
import { EventEmitter } from 'node:events';
import { describe, expect, test, vi } from 'vitest';
import { parse, subscribe } from 'graphql';
import { makeExecutableSchema } from '@graphql-tools/schema';

import {
  JobStatusStream,
  jobEventBus,
  parseJobEvent,
  publishJobEvent,
  subscribeToJobStatus,
  type JobStatusEvent,
} from '../src/redis/job-events.js';
import { jobIdFromChannel } from '../src/redis/subscriber.js';

// The resolvers read the job's current status through job-state (Redis)
vi.mock('../src/redis/job-state.js', () => ({
  readJobStatusEvent: async (jobId: string) =>
    jobId === 'job-1'
      ? { jobId, status: 'AI_ANALYSIS', progress: 85, message: 'AI analysis: 2/3', timestamp: '2026-12-05T10:00:00Z' }
      : null,
  initJobStatus: vi.fn(),
  // job-1 belongs to u-1 (ownership is checked on this record)
  getJobStatusRecord: async (jobId: string) =>
    jobId === 'job-1' ? { job_id: jobId, status: 'AI_ANALYSIS', owner: 'u-1' } : null,
  getJobPairDetails: vi.fn(),
}));

const ev = (status: string, progress: number, message = `${status} ${progress}`): JobStatusEvent => ({
  jobId: 'job-1', status, progress, message, timestamp: '2026-12-05T10:00:00Z',
});

async function take(stream: AsyncIterator<JobStatusEvent>, n: number): Promise<JobStatusEvent[]> {
  const out: JobStatusEvent[] = [];
  for (let i = 0; i < n; i++) {
    const r = await stream.next();
    if (r.done) break;
    out.push(r.value);
  }
  return out;
}

const statuses = (events: JobStatusEvent[]) => events.map((e) => `${e.status}@${e.progress}`);

describe('subscribeToJobStatus', () => {
  test('a finished job sends its final status and completes', async () => {
    const bus = new EventEmitter();
    const stream = await subscribeToJobStatus('job-1', async () => ev('COMPLETE', 100), bus);

    expect(statuses(await take(stream, 5))).toEqual(['COMPLETE@100']);
    expect((await stream.next()).done).toBe(true);
    expect(bus.listenerCount('job-1')).toBe(0);
  });

  test('an unknown job is NOT_FOUND and leaves no listener', async () => {
    const bus = new EventEmitter();
    await expect(subscribeToJobStatus('job-1', async () => null, bus)).rejects.toMatchObject({
      extensions: { code: 'NOT_FOUND' },
    });
    expect(bus.listenerCount('job-1')).toBe(0);
  });

  test('current status first, then live events, until COMPLETE', async () => {
    const bus = new EventEmitter();
    const stream = await subscribeToJobStatus('job-1', async () => ev('HASHING', 40), bus);
    publishJobEvent(ev('AI_ANALYSIS', 70), bus);
    publishJobEvent({ ...ev('AI_ANALYSIS', 70), jobId: 'job-2' }, bus);   // another job's
    publishJobEvent(ev('COMPLETE', 100), bus);
    publishJobEvent(ev('AI_ANALYSIS', 85), bus);                           // after the end

    expect(statuses(await take(stream, 10))).toEqual(['HASHING@40', 'AI_ANALYSIS@70', 'COMPLETE@100']);
    expect(bus.listenerCount('job-1')).toBe(0);
  });

  test('events that raced with the status read are not repeated or reordered', async () => {
    const bus = new EventEmitter();
    let readDone: (e: JobStatusEvent) => void = () => {};
    const opening = subscribeToJobStatus(
      'job-1', () => new Promise<JobStatusEvent>((r) => { readDone = r; }), bus,
    );
    // Published before Redis answered the read, delivered meanwhile
    publishJobEvent(ev('HASHING', 30), bus);
    publishJobEvent(ev('HASHING', 40), bus);
    readDone(ev('HASHING', 40));                  // Redis already had 40
    const stream = await opening;
    publishJobEvent(ev('HASHING', 40), bus);      // late duplicate
    publishJobEvent(ev('COMPARING', 60), bus);
    publishJobEvent(ev('FAILED', 0), bus);

    expect(statuses(await take(stream, 10))).toEqual(['HASHING@40', 'COMPARING@60', 'FAILED@0']);
  });

  test('a stage restarted after a crash is shown once the stream is live', async () => {
    const bus = new EventEmitter();
    const stream = await subscribeToJobStatus('job-1', async () => ev('HASHING', 40), bus);
    publishJobEvent(ev('COMPARING', 60), bus);
    publishJobEvent(ev('EXTRACTING', 5, 'Streaming ZIP from MinIO (attempt 2)'), bus);

    expect(statuses(await take(stream, 3))).toEqual(['HASHING@40', 'COMPARING@60', 'EXTRACTING@5']);
    await stream.return();
  });

  test('return() ends a waiting subscription at once and drops its listener', async () => {
    const bus = new EventEmitter();
    const stream = await subscribeToJobStatus('job-1', async () => ev('HASHING', 40), bus);
    await stream.next();                          // the current status
    const waiting = stream.next();                // nothing published: waits
    await stream.return();

    expect(await waiting).toEqual({ value: undefined, done: true });
    expect(bus.listenerCount('job-1')).toBe(0);
    publishJobEvent(ev('COMPLETE', 100), bus);    // nobody listening: no error
  });
});

describe('Redis messages', () => {
  test('status events are parsed; pair events and junk are not', () => {
    const msg = JSON.stringify({
      jobId: 'job-1', status: 'AI_ANALYSIS', progress: 79, message: 'AI analysis: 1/3', timestamp: 't',
    });
    expect(parseJobEvent('job-1', msg)).toEqual({
      jobId: 'job-1', status: 'AI_ANALYSIS', progress: 79, message: 'AI analysis: 1/3', timestamp: 't',
    });
    expect(parseJobEvent('job-1', JSON.stringify({
      jobId: 'job-1', status: 'AI_ANALYSIS', progress: -1, eventSubtype: 'REPORT_READY',
    }))).toBeNull();
    expect(parseJobEvent('job-1', 'not json')).toBeNull();
    expect(parseJobEvent('job-1', JSON.stringify({ progress: 5 }))).toBeNull();
  });

  test('the job id comes from the channel name', () => {
    expect(jobIdFromChannel('job:3f2a-11:events')).toBe('3f2a-11');
    expect(jobIdFromChannel('worker:x:heartbeat')).toBeNull();
  });
});

describe('GraphQL subscription', () => {
  const SUBSCRIPTION = parse(`
    subscription ($jobId: ID!) {
      jobStatusUpdated(jobId: $jobId) { jobId status progress message }
    }
  `);

  const ADMIN = { id: 'admin-1', email: 'admin@school.edu', role: 'admin' };

  async function schema() {
    const { typeDefs } = await import('../src/graphql/schema.js');
    const { resolvers } = await import('../src/graphql/resolvers/root.js');
    return makeExecutableSchema({ typeDefs, resolvers });
  }

  test('streams the current status, then live events, and completes', async () => {
    const result = await subscribe({
      schema: await schema(), document: SUBSCRIPTION, variableValues: { jobId: 'job-1' },
      contextValue: { user: ADMIN },
    });
    const events = result as AsyncIterableIterator<{ data?: any }>;
    publishJobEvent({
      jobId: 'job-1', status: 'COMPLETE', progress: 100, message: 'Complete: 3 suspicious pairs analysed',
      timestamp: '2026-12-05T10:00:05Z',
    }, jobEventBus());

    const received = [];
    for await (const r of events) received.push(r.data.jobStatusUpdated);
    expect(received).toEqual([
      { jobId: 'job-1', status: 'AI_ANALYSIS', progress: 85, message: 'AI analysis: 2/3' },
      { jobId: 'job-1', status: 'COMPLETE', progress: 100, message: 'Complete: 3 suspicious pairs analysed' },
    ]);
    expect(jobEventBus().listenerCount('job-1')).toBe(0);
  });

  test('an unknown job is a NOT_FOUND GraphQL error', async () => {
    const result = await subscribe({
      schema: await schema(), document: SUBSCRIPTION, variableValues: { jobId: 'nope' },
      contextValue: { user: ADMIN },
    });
    expect((result as any).errors[0].extensions.code).toBe('NOT_FOUND');
  });

  test("someone else's job is NOT_FOUND too, and signing in is required", async () => {
    const stranger = { id: 'u-other', email: 'other@school.edu', role: 'instructor' };
    const theirs = await subscribe({
      schema: await schema(), document: SUBSCRIPTION, variableValues: { jobId: 'job-1' },
      contextValue: { user: stranger },
    });
    expect((theirs as any).errors[0].extensions.code).toBe('NOT_FOUND');
    expect(jobEventBus().listenerCount('job-1')).toBe(0);   // no stream left open

    const anonymous = await subscribe({
      schema: await schema(), document: SUBSCRIPTION, variableValues: { jobId: 'job-1' },
      contextValue: { user: null },
    });
    expect((anonymous as any).errors[0].extensions.code).toBe('UNAUTHENTICATED');
  });
});

test('streams created directly are iterators of themselves', () => {
  const stream = new JobStatusStream('job-1', new EventEmitter());
  expect(stream[Symbol.asyncIterator]()).toBe(stream);
  expect(stream.listening).toBe(true);
});
