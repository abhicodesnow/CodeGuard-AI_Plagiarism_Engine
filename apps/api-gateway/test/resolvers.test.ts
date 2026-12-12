/**
 * The GraphQL resolvers against an in-memory Redis and a fake Kafka producer:
 * what uploadSubmissions publishes, and what jobStatus and suspiciousPairs
 * read back from what the workers wrote.
 */
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { graphql } from 'graphql';
import { makeExecutableSchema } from '@graphql-tools/schema';

import type { PendingUpload } from '../src/storage/upload.handler.js';

const fake = vi.hoisted(() => ({
  published: [] as Array<Record<string, unknown>>,
  hashes: new Map<string, Record<string, string>>(),
  lists: new Map<string, string[]>(),
}));

vi.mock('../src/kafka/producer.js', () => ({
  publishJobCreated: async (event: Record<string, unknown>) => {
    fake.published.push(event);
    return {};
  },
  TOPICS: { SUBMISSIONS: 'submissions' },
}));

vi.mock('../src/redis/client.js', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/redis/client.js')>();
  const hgetall = async (key: string) => fake.hashes.get(key) ?? {};
  const client = {
    hset: async (key: string, values: Record<string, string>) => {
      fake.hashes.set(key, { ...(fake.hashes.get(key) ?? {}), ...values });
      return 1;
    },
    expire: async () => 1,
    publish: async () => 0,
    hgetall,
    lrange: async (key: string) => fake.lists.get(key) ?? [],
    pipeline: () => {
      const keys: string[] = [];
      const pipe = {
        hgetall: (key: string) => { keys.push(key); return pipe; },
        exec: async () => Promise.all(keys.map(async (k) => [null, await hgetall(k)])),
      };
      return pipe;
    },
  };
  return { ...actual, getRedisClient: () => client };
});

const { typeDefs } = await import('../src/graphql/schema.js');
const { resolvers } = await import('../src/graphql/resolvers/root.js');
const schema = makeExecutableSchema({ typeDefs, resolvers });

const ADMIN = { id: 'admin-1', email: 'admin@school.edu', role: 'admin' as const };
const ALICE = { id: 'u-alice', email: 'alice@school.edu', role: 'instructor' as const };
const BOB = { id: 'u-bob', email: 'bob@school.edu', role: 'instructor' as const };
type TestUser = typeof ADMIN | typeof ALICE | null;

/** Runs as an admin (who sees every job) unless another user is given. */
async function run(
  source: string,
  variables: Record<string, unknown> = {},
  upload?: PendingUpload,
  user: TestUser = ADMIN,
) {
  const contextValue = {
    redis: (await import('../src/redis/client.js')).getRedisClient(),
    req: upload ? { __codeguardUpload: upload } : {},
    user,
    sessionToken: null,
  };
  return graphql({ schema, source, variableValues: variables, contextValue });
}

const UPLOAD = `mutation ($input: UploadSubmissionsInput) {
  uploadSubmissions(input: $input) { jobId status }
}`;

const pending = (baseCode: PendingUpload['baseCode'] = null): PendingUpload => ({
  jobId: 'job-1',
  objectKey: 'submissions/job-1.zip',
  sizeBytes: 100,
  baseCode,
  claimed: false,
});

beforeEach(() => {
  fake.published.length = 0;
  fake.hashes.clear();
  fake.lists.clear();
});

describe('uploadSubmissions', () => {
  test('without a threshold, the hash worker default applies', async () => {
    const upload = pending();
    const result = await run(UPLOAD, { input: { label: 'hw3.zip' } }, upload);

    expect(result.errors).toBeUndefined();
    expect(fake.published).toHaveLength(1);
    const event = fake.published[0];
    expect(event).toMatchObject({
      eventType: 'JOB_CREATED', jobId: 'job-1', objectKey: 'submissions/job-1.zip', label: 'hw3.zip',
    });
    expect('similarityThreshold' in event).toBe(false);
    expect('baseCodeKey' in event).toBe(false);
    expect(upload.claimed).toBe(true);
    expect(fake.hashes.get('job:job-1:status')?.status).toBe('PENDING');
  });

  test('the starter code and a threshold are passed on to the hash worker', async () => {
    const upload = pending({ objectKey: 'submissions/job-1-base.zip', sizeBytes: 10 });
    const result = await run(UPLOAD, { input: { similarityThreshold: 0.55 } }, upload);

    expect(result.errors).toBeUndefined();
    expect(fake.published[0]).toMatchObject({
      similarityThreshold: 0.55,
      baseCodeKey: 'submissions/job-1-base.zip',
    });
    expect(upload.claimed).toBe(true);
  });

  test('a threshold out of range is refused and nothing is queued', async () => {
    const upload = pending();
    const result = await run(UPLOAD, { input: { similarityThreshold: 1.5 } }, upload);

    expect(result.errors?.[0].extensions?.code).toBe('BAD_USER_INPUT');
    expect(fake.published).toHaveLength(0);
    expect(upload.claimed).toBe(false);
  });
});

describe('queries', () => {
  test('jobStatus reports submissions, starter code and common code', async () => {
    fake.hashes.set('job:job-1:status', {
      job_id: 'job-1', status: 'AI_ANALYSIS', progress: '70', message: 'queued',
      updated_at: '2026-12-11T10:00:00Z', total_files: '8', total_submissions: '6',
      skipped_files: '1', base_fingerprints: '79', common_fingerprints: '0',
      pairs_total: '1', pairs_done: '0',
    });
    const result = await run(`{ jobStatus(jobId: "job-1") {
      status totalSubmissions totalFiles skippedFiles baseCodeFingerprints commonFingerprints
      suspiciousPairCount pairsAnalyzed } }`);

    expect(result.errors).toBeUndefined();
    expect(result.data?.jobStatus).toEqual({
      status: 'AI_ANALYSIS', totalSubmissions: 6, totalFiles: 8, skippedFiles: 1,
      baseCodeFingerprints: 79, commonFingerprints: 0, suspiciousPairCount: 1, pairsAnalyzed: 0,
    });
  });

  test('without starter code, baseCodeFingerprints is null', async () => {
    fake.hashes.set('job:job-2:status', {
      job_id: 'job-2', status: 'COMPLETE', progress: '100', message: 'done',
      updated_at: '2026-12-11T10:00:00Z', total_submissions: '3',
    });
    const result = await run('{ jobStatus(jobId: "job-2") { totalSubmissions baseCodeFingerprints } }');
    expect(result.data?.jobStatus).toEqual({ totalSubmissions: 3, baseCodeFingerprints: null });
  });

  test('suspiciousPairs reads the pair fields the hash worker stored', async () => {
    fake.hashes.set('job:job-1:status', { job_id: 'job-1', status: 'COMPLETE' });
    fake.lists.set('job:job-1:pairs', ['p1', 'p2']);
    fake.hashes.set('job:job-1:pair:p1', {
      pairId: 'p1', fileAName: 'alice', fileBName: 'bob', similarityScore: '0.97',
      containmentScore: '0.98', sharedFingerprints: '83', linesA: '87', linesB: '48',
      matchedLinesA: '76', matchedLinesB: '39',
      filesA: '["main.cpp", "main_old.cpp"]', filesB: '["main.cpp", "stats.h"]',
    });
    fake.hashes.set('job:job-1:report:p1', {
      verdict: 'LIKELY_PLAGIARISM', confidence: '0.9', objectKey: 'reports/job-1/p1.json',
      needsReview: '0', isFallback: '0',
    });
    // An older record (schema 1): none of the new fields, and a list that isn't JSON
    fake.hashes.set('job:job-1:pair:p2', {
      pairId: 'p2', fileAName: 'a.cpp', fileBName: 'b.cpp', similarityScore: '0.5', filesA: 'oops',
    });

    const result = await run(`{ suspiciousPairs(jobId: "job-1") {
      pairId fileAName fileBName similarityScore containmentScore sharedFingerprints
      filesA filesB linesA linesB matchedLinesA matchedLinesB verdict forensicReportKey needsReview
      isFallback
    } }`);

    expect(result.errors).toBeUndefined();
    expect(result.data?.suspiciousPairs).toEqual([
      {
        pairId: 'p1', fileAName: 'alice', fileBName: 'bob', similarityScore: 0.97,
        containmentScore: 0.98, sharedFingerprints: 83,
        filesA: ['main.cpp', 'main_old.cpp'], filesB: ['main.cpp', 'stats.h'],
        linesA: 87, linesB: 48, matchedLinesA: 76, matchedLinesB: 39,
        verdict: 'LIKELY_PLAGIARISM', forensicReportKey: 'reports/job-1/p1.json', needsReview: false,
        isFallback: false,
      },
      {
        pairId: 'p2', fileAName: 'a.cpp', fileBName: 'b.cpp', similarityScore: 0.5,
        containmentScore: null, sharedFingerprints: null, filesA: [], filesB: [],
        linesA: null, linesB: null, matchedLinesA: null, matchedLinesB: null,
        verdict: null, forensicReportKey: null, needsReview: false, isFallback: null,
      },
    ]);
  });
});


describe('sign-in and ownership', () => {
  const job = (id: string, owner?: string) =>
    fake.hashes.set(`job:${id}:status`, {
      job_id: id, status: 'COMPLETE', progress: '100', message: 'done',
      updated_at: '2026-12-11T10:00:00Z', ...(owner ? { owner } : {}),
    });
  const STATUS = (id: string) => `{ jobStatus(jobId: "${id}") { jobId } }`;

  test('everything but me needs a signed-in user', async () => {
    job('job-1', ALICE.id);
    for (const source of [STATUS('job-1'), '{ suspiciousPairs(jobId: "job-1") { pairId } }']) {
      const result = await run(source, {}, undefined, null);
      expect(result.errors?.[0].extensions?.code).toBe('UNAUTHENTICATED');
    }
    const upload = pending();
    const result = await run(UPLOAD, {}, upload, null);
    expect(result.errors?.[0].extensions?.code).toBe('UNAUTHENTICATED');
    expect(fake.published).toHaveLength(0);                 // nothing queued
    expect(upload.claimed).toBe(false);                     // the stored ZIP is removed
    expect((await run('{ me { email } }', {}, undefined, null)).data?.me).toBeNull();
  });

  test('the uploader owns the job', async () => {
    const result = await run(UPLOAD, {}, pending(), ALICE);
    expect(result.errors).toBeUndefined();
    expect(fake.hashes.get('job:job-1:status')?.owner).toBe(ALICE.id);
  });

  test("an instructor sees their own jobs, and nobody else's", async () => {
    job('mine', ALICE.id);
    job('theirs', BOB.id);
    job('legacy');                                          // uploaded before sign-in existed
    fake.lists.set('job:theirs:pairs', ['p1']);
    fake.hashes.set('job:theirs:pair:p1', { pairId: 'p1', fileAName: 'a', fileBName: 'b' });

    expect((await run(STATUS('mine'), {}, undefined, ALICE)).data?.jobStatus).toEqual({ jobId: 'mine' });
    // Someone else's job reads as one that doesn't exist
    expect((await run(STATUS('theirs'), {}, undefined, ALICE)).data?.jobStatus).toBeNull();
    expect((await run(STATUS('legacy'), {}, undefined, ALICE)).data?.jobStatus).toBeNull();
    const pairs = await run('{ suspiciousPairs(jobId: "theirs") { pairId } }', {}, undefined, ALICE);
    expect(pairs.data?.suspiciousPairs).toEqual([]);
  });

  test('an admin sees every job', async () => {
    job('theirs', BOB.id);
    job('legacy');
    expect((await run(STATUS('theirs'))).data?.jobStatus).toEqual({ jobId: 'theirs' });
    expect((await run(STATUS('legacy'))).data?.jobStatus).toEqual({ jobId: 'legacy' });
  });

  test('me is the signed-in user', async () => {
    expect((await run('{ me { email role } }', {}, undefined, ALICE)).data?.me)
      .toEqual({ email: ALICE.email, role: 'instructor' });
  });
});
