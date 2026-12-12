/**
 * Root resolvers for the Codeguard API Gateway.
 *
 * - Mutation.uploadSubmissions: ZIP (+ starter code) → MinIO → Redis PENDING → Kafka JOB_CREATED → 202
 * - Query.jobStatus: Redis HGETALL
 * - Query.suspiciousPairs: Redis LRANGE pair IDs
 * - Subscription.jobStatusUpdated: current status, then live events, until COMPLETE/FAILED
 */

import { GraphQLError } from 'graphql';
import { v4 as uuidv4 } from 'uuid';
import { z } from 'zod';

import type { PendingUpload } from '../../storage/upload.handler.js';
import { publishJobCreated, TOPICS } from '../../kafka/producer.js';
import {
  initJobStatus,
  getJobStatusRecord,
  getJobPairDetails,
  readJobStatusEvent,
} from '../../redis/job-state.js';
import { REDIS_KEYS } from '../../redis/client.js';
import { BUCKET_SUBMISSIONS } from '../../storage/minio.client.js';
import { subscribeToJobStatus, type JobStatusEvent } from '../../redis/job-events.js';
import type { CodeguardContext } from '../context.js';

// ── Input validation ────────────────────────────────────────────────────────

function toInt(value: string | undefined): number | null {
  if (value === undefined || value === '') return null;
  const n = parseInt(value, 10);
  return Number.isNaN(n) ? null : n;
}

const UploadInputSchema = z.object({
  // Left out (or null): the hash worker's default threshold applies
  similarityThreshold: z.number().min(0).max(1).nullish(),
  label: z.string().max(200).optional(),
});


export const resolvers = {

  // ── Mutation ──────────────────────────────────────────────────────────────

  Mutation: {
    uploadSubmissions: async (
      _parent: unknown,
      { input }: { input?: { similarityThreshold?: number | null; label?: string } },
      context: CodeguardContext,
    ) => {
      // ── 1. Validate input ───────────────────────────────────────────────
      const parsed = UploadInputSchema.safeParse(input ?? {});
      if (!parsed.success) {
        throw new GraphQLError('Invalid input', {
          extensions: {
            code: 'BAD_USER_INPUT',
            details: parsed.error.flatten(),
          },
        });
      }
      const { similarityThreshold, label } = parsed.data;

      // ── 2. Get the raw request for multipart parsing ──────────────────
      const req = context.req;
      if (!req) {
        throw new GraphQLError('No request context available', {
          extensions: { code: 'INTERNAL_SERVER_ERROR' },
        });
      }

      // The multipart middleware (index.ts) already streamed the ZIP to MinIO.
      // Unless this resolver claims it, it is removed after the response.
      const uploadResult = (req as any).__codeguardUpload as PendingUpload | undefined;

      if (!uploadResult) {
        throw new GraphQLError(
          'uploadSubmissions requires a multipart/form-data request with a "file" field. ' +
          'Send the ZIP file as a form field named "file".',
          { extensions: { code: 'BAD_USER_INPUT' } },
        );
      }

      const jobId = uploadResult.jobId;
      const baseCodeKey = uploadResult.baseCode?.objectKey;

      // ── 3. Initialize Redis state BEFORE Kafka produce ────────────────
      // Guarantees: any subscriber polling immediately sees PENDING, not 404
      try {
        await initJobStatus(jobId, label);
      } catch (err) {
        throw new GraphQLError('Failed to initialize job state', {
          extensions: { code: 'INTERNAL_SERVER_ERROR' },
        });
      }

      // ── 4. Produce JOB_CREATED event to Kafka ─────────────────────────
      try {
        await publishJobCreated({
          schemaVersion:       1,
          eventType:           'JOB_CREATED',
          jobId,
          bucketName:          BUCKET_SUBMISSIONS,
          objectKey:           uploadResult.objectKey,
          // submissionZipKey mirrors objectKey — required by hash-worker handler.py
          submissionZipKey:    uploadResult.objectKey,
          submittedAt:         new Date().toISOString(),
          fileCount:           -1,    // Unknown until worker unzips
          ...(similarityThreshold != null ? { similarityThreshold } : {}),
          ...(baseCodeKey ? { baseCodeKey } : {}),
          label,
        });
      } catch (err) {
        // Kafka failed AFTER MinIO success + Redis PENDING.
        // Mark FAILED in Redis so the client doesn't wait forever.
        await context.redis.hset(REDIS_KEYS.jobStatus(jobId), {
          status:     'FAILED',
          progress:   '0',
          message:    'Job created but event broker unavailable. Please retry.',
          updated_at: new Date().toISOString(),
        });

        console.error(`[mutation] Kafka produce failed | job=${jobId}:`, err);
        throw new GraphQLError(
          'Job created but could not be queued for processing. Please retry.',
          { extensions: { code: 'BROKER_ERROR' } },
        );
      }

      uploadResult.claimed = true;   // the job owns the ZIP (and the starter code) now
      console.log(
        `[mutation] Upload complete | job=${jobId} | key=${uploadResult.objectKey} | size=${uploadResult.sizeBytes}` +
        (baseCodeKey ? ` | starter code=${baseCodeKey}` : ''),
      );

      // ── 5. Return 202-equivalent response ─────────────────────────────
      return {
        jobId,
        status:    'PENDING',
        progress:  0,
        message:   label ? `Job "${label}" queued` : 'Job queued for processing',
        updatedAt: new Date().toISOString(),
      };
    },
  },


  // ── Query ─────────────────────────────────────────────────────────────────

  Query: {
    jobStatus: async (
      _parent: unknown,
      { jobId }: { jobId: string },
      _context: CodeguardContext,
    ) => {
      const record = await getJobStatusRecord(jobId);
      if (!record) return null;

      return {
        jobId:     record.job_id ?? jobId,
        status:    record.status,
        progress:  toInt(record.progress) ?? 0,
        message:   record.message ?? '',
        updatedAt: record.updated_at,
        createdAt: record.created_at ?? null,
        label:     record.label ?? null,
        suspiciousPairCount:  toInt(record.pairs_total),
        pairsAnalyzed:        toInt(record.pairs_done),
        totalSubmissions:     toInt(record.total_submissions),
        totalFiles:           toInt(record.total_files),
        skippedFiles:         toInt(record.skipped_files),
        baseCodeFingerprints: toInt(record.base_fingerprints),
        commonFingerprints:   toInt(record.common_fingerprints),
      };
    },

    suspiciousPairs: async (
      _parent: unknown,
      { jobId }: { jobId: string },
      _context: CodeguardContext,
    ) => {
      const pairs = await getJobPairDetails(jobId);
      return pairs.map((pair) => ({
        pairId:             pair.pairId,
        jobId,
        fileAName:          pair.fileAName,
        fileBName:          pair.fileBName,
        similarityScore:    pair.similarityScore,
        containmentScore:   pair.containmentScore,
        sharedFingerprints: pair.sharedFingerprints,
        filesA:             pair.filesA,
        filesB:             pair.filesB,
        linesA:             pair.linesA,
        linesB:             pair.linesB,
        matchedLinesA:      pair.matchedLinesA,
        matchedLinesB:      pair.matchedLinesB,
        verdict:            pair.verdict,
        confidence:         pair.confidence,
        forensicReportKey:  pair.reportKey,
        needsReview:        pair.needsReview,
        isFallback:         pair.isFallback,
      }));
    },
  },


  // ── Subscription ──────────────────────────────────────────────────────────

  Subscription: {
    jobStatusUpdated: {
      /**
       * The job's current status first, then its live events (only this
       * job's: the event bus is keyed by jobId); completes after COMPLETE or
       * FAILED. Unknown jobs fail with NOT_FOUND. See redis/job-events.ts.
       */
      subscribe: (_parent: unknown, { jobId }: { jobId: string }) =>
        subscribeToJobStatus(jobId, readJobStatusEvent),

      resolve: (event: JobStatusEvent) => event,
    },
  },
};
