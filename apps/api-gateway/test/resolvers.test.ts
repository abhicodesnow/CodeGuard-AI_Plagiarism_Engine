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

async function run(
  source: string,
  variables: Record<string, unknown> = {},
  upload?: PendingUpload,
) {
  const contextValue = {
    redis: (await import('../src/redis/client.js')).getRedisClient(),
    req: upload ? { __codeguardUpload: upload } : {},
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
