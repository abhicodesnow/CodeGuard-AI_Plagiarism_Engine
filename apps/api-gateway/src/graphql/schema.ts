/**
 * GraphQL SDL schema for Codeguard API Gateway.
 *
 * Types mirror shared/types/index.ts exactly.
 * Changes here MUST be reflected in the TypeScript event interfaces.
 */

export const typeDefs = /* GraphQL */ `
  # ── Scalars ──────────────────────────────────────────────────────────────────

  """ISO 8601 UTC datetime string. Example: "2024-01-15T10:30:00Z"."""
  scalar DateTime

  """0.0–1.0 similarity ratio. Example: 0.8473."""
  scalar SimilarityScore


  # ── Enums ─────────────────────────────────────────────────────────────────────

  """
  Job status state machine.
  Transitions move forward, except that a stage restarts from its beginning
  when a worker crashed while running it.
  """
  enum JobStatus {
    PENDING
    EXTRACTING
    PARSING
    HASHING
    COMPARING
    AI_ANALYSIS
    COMPLETE
    FAILED
  }


  # ── Types ─────────────────────────────────────────────────────────────────────

  type Job {
    jobId: ID!
    status: JobStatus!
    progress: Int!
    message: String!
    updatedAt: DateTime
    createdAt: DateTime
    """Optional label given at upload (the web app sends the ZIP's file name)."""
    label: String
    """Pairs flagged by the hash stage. Null until COMPARING finishes."""
    suspiciousPairCount: Int
    """Flagged pairs that already have a forensic report."""
    pairsAnalyzed: Int
    """C/C++ files parsed and fingerprinted."""
    totalFiles: Int
    """Files skipped (too large, not UTF-8, unparseable)."""
    skippedFiles: Int
    """Pairs the LSH index proposed for an exact Jaccard check."""
    candidatePairs: Int
  }

  """
  A pair of submissions flagged as structurally similar.
  Populated after the hash worker completes COMPARING stage.
  """
  type SuspiciousPair {
    pairId: ID!
    jobId: ID!
    fileAName: String
    fileBName: String
    similarityScore: SimilarityScore
    """LIKELY_PLAGIARISM | POSSIBLE_COINCIDENCE | INCONCLUSIVE. Null until the AI report is stored."""
    verdict: String
    """0.0–1.0 confidence of the verdict. Null until the AI report is stored."""
    confidence: Float
    """MinIO key of the report in the reports bucket (reports/{jobId}/{pairId}.json)."""
    forensicReportKey: String
    """
    True when a person should check the AI verdict: the pair is very similar
    but the AI did not call it plagiarism, or a file looks like it addresses
    the AI grader. The report's review_reasons says which. False until the
    report is stored.
    """
    needsReview: Boolean!
  }

  """
  Real-time status event streamed to subscribed clients.
  Published once per status transition by the hash or AI worker.
  """
  type JobStatusEvent {
    jobId: ID!
    status: JobStatus!
    progress: Int!
    message: String!
    timestamp: DateTime!
    suspiciousPairs: [SuspiciousPair!]
  }


  # ── Input Types ───────────────────────────────────────────────────────────────

  input UploadSubmissionsInput {
    """
    Similarity threshold for flagging pairs. Default: 0.70.
    Range: 0.0 (flag everything) to 1.0 (flag only identical files).
    """
    similarityThreshold: Float = 0.70

    """
    Optional label for the job (e.g., "CS101 Assignment 3").
    """
    label: String
  }


  # ── Mutations ─────────────────────────────────────────────────────────────────

  type Mutation {
    """
    Upload a ZIP file of C++ code submissions for plagiarism analysis.

    The ZIP file is passed as a multipart form field named "file".
    This mutation:
    1. Streams the ZIP to MinIO (never buffered in API memory)
    2. Writes PENDING status to Redis
    3. Produces a JOB_CREATED event to Kafka
    4. Returns immediately with the jobId — processing is asynchronous

    Use jobStatusUpdated subscription to track progress.
    """
    uploadSubmissions(input: UploadSubmissionsInput): Job!
  }


  # ── Queries ───────────────────────────────────────────────────────────────────

  type Query {
    """
    Retrieve the current status of a job.
    Returns null if the job does not exist or has expired (TTL: 24h).
    """
    jobStatus(jobId: ID!): Job

    """
    Suspicious pairs of a job, highest similarity first.
    Empty until the hash stage has finished comparing. Verdicts fill in as the
    AI analysis stores each report.
    """
    suspiciousPairs(jobId: ID!): [SuspiciousPair!]!
  }


  # ── Subscriptions ─────────────────────────────────────────────────────────────

  type Subscription {
    """
    Subscribe to real-time status updates for a specific job.

    The first event is the job's current status (so a late subscriber, or one
    to a finished job, is never left waiting); then come the events the hash
    and AI workers publish via Redis Pub/Sub. The subscription completes after
    COMPLETE or FAILED. Fails with NOT_FOUND for an unknown or expired job.
    """
    jobStatusUpdated(jobId: ID!): JobStatusEvent!
  }
`;
