/**
 * API Gateway's Redis job state writes.
 *
 * The API gateway only writes the initial PENDING state.
 * All subsequent transitions (EXTRACTING → PARSING → ... → COMPLETE)
 * are written by the hash worker and AI worker.
 */

import { getRedisClient, REDIS_KEYS, JOB_STATUS_TTL } from './client.js';
import type { JobStatusEvent } from './job-events.js';

export interface JobStatusRecord {
  job_id:     string;
  status:     string;
  progress:   string;
  message:    string;
  updated_at: string;
  created_at?: string;
  // Set along the way by the workers (absent until then)
  label?:           string;
  total_files?:     string;
  skipped_files?:   string;
  candidate_pairs?: string;
  pairs_total?:     string;
  pairs_done?:      string;
}

export interface JobPairRecord {
  pairId:          string;
  fileAName:       string | null;
  fileBName:       string | null;
  similarityScore: number | null;
  verdict:         string | null;
  confidence:      number | null;
  reportKey:       string | null;
  needsReview:     boolean;
}

export async function initJobStatus(
  jobId: string,
  label?: string,
): Promise<void> {
  const redis = getRedisClient();
  const key   = REDIS_KEYS.jobStatus(jobId);
  const now   = new Date().toISOString();

  // Write initial PENDING state BEFORE Kafka produce.
  // Guarantees: any subscriber polling immediately sees PENDING, not 404.
  await redis.hset(key, {
    job_id:     jobId,
    status:     'PENDING',
    progress:   '0',
    message:    label ? `Job "${label}" queued` : 'Job queued for processing',
    updated_at: now,
    created_at: now,
    ...(label ? { label } : {}),
  });

  await redis.expire(key, JOB_STATUS_TTL);

  // Publish initial PENDING event to Pub/Sub for any active subscription
  const payload = JSON.stringify({
    jobId,
    status:    'PENDING',
    progress:  0,
    message:   label ? `Job "${label}" queued` : 'Job queued for processing',
    timestamp: now,
  });
  await redis.publish(REDIS_KEYS.jobEvents(jobId), payload);

  console.log(`[redis] Job initialized | job=${jobId} | status=PENDING`);
}

export async function getJobStatusRecord(
  jobId: string,
): Promise<JobStatusRecord | null> {
  const redis = getRedisClient();
  const raw   = await redis.hgetall(REDIS_KEYS.jobStatus(jobId));

  if (!raw || Object.keys(raw).length === 0) return null;

  return raw as unknown as JobStatusRecord;
}

/** The job's current status as a subscription event, or null if the job is unknown. */
export async function readJobStatusEvent(jobId: string): Promise<JobStatusEvent | null> {
  const record = await getJobStatusRecord(jobId);
  if (!record || !record.status) return null;
  return {
    jobId,
    status:    record.status,
    progress:  toNumber(record.progress) ?? 0,
    message:   record.message ?? '',
    timestamp: record.updated_at ?? record.created_at ?? new Date().toISOString(),
  };
}

export async function getJobPairs(jobId: string): Promise<string[]> {
  const redis = getRedisClient();
  return redis.lrange(REDIS_KEYS.jobPairs(jobId), 0, -1);
}

function toNumber(value: string | undefined): number | null {
  if (value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/**
 * All suspicious pairs of a job with file names, score and — once the
 * ai-worker has stored the report — verdict and confidence.
 * One pipelined round trip; ordered by similarity (highest first), the order
 * the hash-worker wrote the pair list in.
 */
export async function getJobPairDetails(jobId: string): Promise<JobPairRecord[]> {
  const redis   = getRedisClient();
  const pairIds = await redis.lrange(REDIS_KEYS.jobPairs(jobId), 0, -1);
  if (pairIds.length === 0) return [];

  const pipeline = redis.pipeline();
  for (const pairId of pairIds) {
    pipeline.hgetall(REDIS_KEYS.pairMeta(jobId, pairId));
    pipeline.hgetall(REDIS_KEYS.pairReport(jobId, pairId));
  }
  const results = (await pipeline.exec()) ?? [];

  return pairIds.map((pairId, i) => {
    const [metaErr, meta]     = results[2 * i]     ?? [null, {}];
    const [reportErr, report] = results[2 * i + 1] ?? [null, {}];
    const m = (metaErr ? {} : meta ?? {}) as Record<string, string>;
    const r = (reportErr ? {} : report ?? {}) as Record<string, string>;
    return {
      pairId,
      fileAName:       m.fileAName ?? null,
      fileBName:       m.fileBName ?? null,
      similarityScore: toNumber(m.similarityScore),
      verdict:         r.verdict ?? null,
      confidence:      toNumber(r.confidence),
      reportKey:       r.objectKey ?? null,
      needsReview:     r.needsReview === '1',
    };
  });
}
