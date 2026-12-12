/**
 * Codeguard Kafka Event Schemas (JOB_CREATED v1, SUSPICIOUS_PAIR v2)
 *
 * IMPORTANT: All Kafka message payloads are serialized as JSON using these types.
 * Any field addition is backward-compatible. Field removal or rename is a BREAKING CHANGE
 * and requires a schema version bump + consumer migration window.
 *
 * Both the Node.js API gateway and the Python workers must conform to these shapes.
 * The Python equivalents are plain dicts validated with a matching dataclass structure.
 */

// ── Topic: submissions ─────────────────────────────────────────────────────

/**
 * Produced by: api-gateway
 * Consumed by: hash-worker
 * Partition key: jobId (ensures all events for one job land on the same partition)
 */
export interface JobCreatedEvent {
  schemaVersion: 1;
  eventType: 'JOB_CREATED';
  jobId: string;                      // UUID v4
  bucketName: string;                 // MinIO bucket name
  objectKey: string;                  // MinIO object path: submissions/{jobId}.zip
  submissionZipKey?: string;          // Legacy alias of objectKey (older hash-workers read this)
  submittedAt: string;                // ISO 8601 UTC
  fileCount: number;                  // -1: unknown until the hash-worker reads the ZIP
  similarityThreshold?: number;       // 0.0–1.0; the hash-worker flags pairs at or above it.
                                      // Left out: its default (SUSPICIOUS_PAIR_THRESHOLD, 0.40)
  baseCodeKey?: string;               // Starter code in the same bucket, a ZIP or one source file:
                                      // submissions/{jobId}-base{ext}. Its code is removed from
                                      // every submission before they are compared.
  label?: string;                     // Optional human label (e.g. the uploaded ZIP's name)
}

// ── Topic: suspicious-pairs ────────────────────────────────────────────────

/** Lines startA–endA of submission A's document match lines startB–endB of B's (1-based, inclusive). */
export interface MatchRange {
  startA: number;
  endA: number;
  startB: number;
  endB: number;
}

/**
 * A pair of *submissions*: everything one student handed in (a top-level
 * folder of the upload, a ZIP inside it, or a file at its top level). Each
 * submission is one document: its only file, or all of its files one after
 * another under "// ===== path =====" header lines. Line numbers refer to
 * those documents.
 *
 * Produced by: hash-worker
 * Consumed by: ai-worker
 * Partition key: jobId (keeps all pairs from same job on same partition)
 */
export interface SuspiciousPairEvent {
  schemaVersion: 2;                   // 1: pairs of files, Jaccard similarity, none of
                                      // the fields after detectedAt
  eventType: 'SUSPICIOUS_PAIR';
  jobId: string;
  pairId: string;                     // sha256(jobId:sorted(nameA|nameB))[:12] — see make_pair_id in shared/schemas.py
  fileAName: string;                  // Submission name, e.g. "alice" ("alice.cpp" for a lone file)
  fileBName: string;
  fileAObjectKey: string;             // Its document in the reports bucket: extracted/{jobId}/{fileAName}
  fileBObjectKey: string;
  similarityScore: number;            // 2|A∩B| / (|A|+|B|) of the fingerprints left after the
                                      // starter-code and common-code filters, 0.0–1.0
  fingerprintSizeA: number;           // |A|, |B|
  fingerprintSizeB: number;
  detectedAt: string;                 // ISO 8601 UTC
  containmentScore: number;           // |A∩B| / min(|A|, |B|)
  sharedFingerprints: number;         // |A∩B|
  filesA: string[];                   // Files of each submission, in document order
  filesB: string[];
  linesA: number;                     // Lines of each document
  linesB: number;
  matchedLinesA: number;              // Lines of each document inside a match
  matchedLinesB: number;
  matches: MatchRange[];              // Matching passages in A's order (at most 200, the longest)
  rank: number;                       // Place among the job's pairs, most similar first (1-based);
                                      // the ai-worker reviews the first LLM_MAX_PAIRS_PER_JOB
}

// ── Topic: forensic-results ────────────────────────────────────────────────

/**
 * Produced by: ai-worker
 * Consumed by: api-gateway (for WebSocket fan-out)
 * Partition key: jobId
 */
export interface ForensicResultEvent {
  schemaVersion: 1;
  eventType: 'FORENSIC_RESULT';
  jobId: string;
  pairId: string;
  reportObjectKey: string;            // MinIO key: reports/{jobId}/{pairId}.json
  verdict: 'LIKELY_PLAGIARISM' | 'POSSIBLE_COINCIDENCE' | 'INCONCLUSIVE';
  confidence: number;                 // 0.0–1.0
  obfuscationTechniques: string[];
  completedAt: string;                // ISO 8601 UTC
  llmModelUsed: string;
  tokensUsed: number;
}

// ── Topic: job-lifecycle ───────────────────────────────────────────────────

/**
 * Produced by: hash-worker (transitions) and ai-worker (final complete)
 * Consumed by: api-gateway (for WebSocket + Redis state update)
 */
export interface JobStatusEvent {
  schemaVersion: 1;
  eventType: 'JOB_STATUS';
  jobId: string;
  status: JobStatus;
  progress: number;                   // 0–100 integer
  message: string;                    // Human-readable; shown in LiveTerminal
  timestamp: string;                  // ISO 8601 UTC
  workerInstance?: string;            // Optional: hostname of the worker (debugging)
  metadata?: Record<string, unknown>; // Phase-specific data (e.g., filesProcessed)
}

/**
 * JobStatus State Machine — transition ownership
 *
 * State flow:
 *   PENDING → EXTRACTING → PARSING → HASHING → COMPARING → AI_ANALYSIS → COMPLETE
 *                                                                      ↘ FAILED
 *
 * Transition ownership:
 *   PENDING      → set by api-gateway when JOB_CREATED is published
 *   EXTRACTING   → set by hash-worker when ZIP download from MinIO starts
 *   PARSING      → set by hash-worker when tree-sitter AST loop starts
 *   HASHING      → set by hash-worker when Winnowing fingerprinting starts
 *   COMPARING    → set by hash-worker when the submissions are compared
 *   AI_ANALYSIS  → set by ai-worker when first LLM call fires
 *   COMPLETE     → set by ai-worker after last ForensicResult is stored
 *   FAILED       → set by either worker on unrecoverable error
 */
export type JobStatus =
  | 'PENDING'
  | 'EXTRACTING'       // Downloading + unzipping the ZIP from MinIO
  | 'PARSING'          // Tree-sitter AST parsing
  | 'HASHING'          // Winnowing fingerprints
  | 'COMPARING'        // Every pair of submissions scored exactly
  | 'AI_ANALYSIS'      // LLM forensic analysis
  | 'COMPLETE'
  | 'FAILED';

// ── Dead Letter ────────────────────────────────────────────────────────────

/**
 * Shape of messages that land in the dead-letter topic.
 * The original message payload is re-published with these headers attached.
 */
export interface DLQHeaders {
  'original-topic': string;
  'original-partition': string;
  'original-offset': string;
  'failure-reason': string;           // Truncated to 500 chars
  'failed-attempts': string;
  'failed-at': string;                // Unix timestamp
  'schema-version': string;
}

// ── MinIO Object Path Conventions ─────────────────────────────────────────
//
// These are the agreed path formats used by all services. Any change here
// requires updates in api-gateway, hash-worker, and ai-worker.

export const MINIO_PATHS = {
  /** Raw ZIP uploads from the API gateway (submissions bucket) */
  submission: (jobId: string) => `submissions/${jobId}.zip`,
  /** Starter code uploaded with a job, ".zip" or a source extension (submissions bucket) */
  baseCode: (jobId: string, extension: string) => `submissions/${jobId}-base${extension.toLowerCase()}`,
  /** Hash-stage result summary (submissions bucket) */
  results: (jobId: string) => `results/${jobId}.json`,
  /** Document of each flagged submission (reports bucket; path is sanitised by the hash-worker) */
  extractedFile: (jobId: string, submission: string) => `extracted/${jobId}/${submission}`,
  /** AI forensic reports, one per suspicious pair (reports bucket) */
  forensicReport: (jobId: string, pairId: string) => `reports/${jobId}/${pairId}.json`,
} as const;

// ── Redis Key Patterns (not Kafka, but kept here as the shared contract) ───

export const REDIS_KEYS = {
  /**
   * Hash: status, progress, message, updated_at, label, total_files,
   * total_submissions, skipped_files, base_fingerprints (only with starter
   * code), common_fingerprints, pairs_total, pairs_done
   */
  jobStatus: (jobId: string) => `job:${jobId}:status`,
  /** Pub/Sub channel for status events */
  jobEvents: (jobId: string) => `job:${jobId}:events`,
  /** List of pair IDs, highest similarity first */
  jobPairs: (jobId: string) => `job:${jobId}:pairs`,
  /**
   * Hash (written by hash-worker): fileAName, fileBName, similarityScore,
   * containmentScore, sharedFingerprints, fingerprintSizeA/B, linesA/B,
   * matchedLinesA/B, filesA/B (JSON lists)
   */
  pairMeta: (jobId: string, pairId: string) => `job:${jobId}:pair:${pairId}`,
  /** Hash: verdict, confidence, objectKey, needsReview "1"/"0" (written by ai-worker once the report is stored) */
  pairReport: (jobId: string, pairId: string) => `job:${jobId}:report:${pairId}`,
  /** Set of pair IDs whose report is stored — drives AI progress and COMPLETE */
  aiDone: (jobId: string) => `job:${jobId}:ai_done`,
  workerHeartbeat: (hostname: string) => `worker:${hostname}:heartbeat`,
} as const;

// ── Kafka Topic Constants ─────────────────────────────────────────────────
//
// Python workers must use string literals that EXACTLY match these values.
// These strings match the topics created by infra/kafka/init-topics.sh.

export const KAFKA_TOPICS = {
  SUBMISSIONS: 'submissions',
  SUSPICIOUS_PAIRS: 'suspicious-pairs',
  FORENSIC_RESULTS: 'forensic-results',
  JOB_LIFECYCLE: 'job-lifecycle',
  DEAD_LETTER: 'dead-letter',
} as const;

// ── Kafka Consumer Group Names ────────────────────────────────────────────
//
// Each worker type uses a dedicated consumer group for partition balancing.
// Scaling workers (docker compose up --scale hash-worker=4) auto-balances
// partitions across group members.

export const CONSUMER_GROUPS = {
  HASH_WORKERS: 'hash-workers',
  AI_WORKERS: 'ai-workers',
} as const;

// ── Kafka Partition Key Convention ────────────────────────────────────────
//
// All messages use jobId (plain UUID string, no prefix) as the partition key.
// This ensures all messages for a single job land on the same partition,
// enabling ordered processing per job.
//
// In Python (confluent-kafka): producer.produce(key=job_id.encode('utf-8'))
// In TypeScript (kafkajs):     producer.send({ messages: [{ key: jobId, ... }] })

// ── Similarity Score Convention ───────────────────────────────────────────
//
// All similarity scores are in the range [0.0, 1.0] (NOT 0–100).
// This applies to:
//   - SuspiciousPairEvent.similarityScore and containmentScore
//   - ForensicResultEvent.confidence
//   - JobCreatedEvent.similarityThreshold
//   - comparator.py similarity() and containment() return values

// ── Phase 5 Added Types ───────────────────────────────────────────────────
export type Verdict = 'LIKELY_PLAGIARISM' | 'POSSIBLE_COINCIDENCE' | 'INCONCLUSIVE';

export interface SuspiciousPair {
  pairId: string;
  /** Submission names */
  fileA: string;
  fileB: string;
  similarity: number;
  containment?: number | null;
  /** Set once the ai-worker has stored this pair's report */
  verdict?: Verdict | null;
  confidence?: number | null;
  /** True when a person should check the pair (see ForensicReport.review_reasons) */
  needsReview?: boolean | null;
  /** True when the pair has no AI verdict of its own (ForensicReport.is_fallback) */
  isFallback?: boolean | null;
}

/** JSON stored at reports/{jobId}/{pairId}.json in the reports bucket. */
export interface ForensicReport {
  schemaVersion?: number;
  pairId: string;
  jobId: string;
  fileAName?: string;
  fileBName?: string;
  similarityScore?: number;
  /** The hash-worker's findings (report schema 2): see SuspiciousPairEvent */
  containmentScore?: number;
  sharedFingerprints?: number;
  filesA?: string[];
  filesB?: string[];
  linesA?: number;
  linesB?: number;
  matchedLinesA?: number;
  matchedLinesB?: number;
  /** Line ranges of file_a_diff / file_b_diff that match each other */
  matches?: MatchRange[];
  verdict: Verdict;
  confidence: number;
  obfuscation_techniques?: string[];
  evidence_summary: string;
  /**
   * Each submission's document (possibly cut short at the end) for the
   * side-by-side view. Line numbers in matches refer to these.
   */
  file_a_diff?: string;
  file_b_diff?: string;
  /** True when no LLM verdict was produced (LLM unreachable/unconfigured, source missing) */
  is_fallback?: boolean;
  /**
   * Only in reports stored before every pair got its own AI verdict: false when
   * the verdict was inherited from the most similar pair of a group.
   */
  isRepresentative?: boolean;
  representativePairId?: string;
  groupSize?: number;
  model?: string | null;
  generatedAt?: string;
  /**
   * True when a person should check the verdict: the pair is very similar but
   * the AI did not call it plagiarism, or a file looks like it addresses the
   * AI grader (prompt injection). review_reasons says which, in plain words.
   */
  needs_review?: boolean;
  review_reasons?: string[];
}
