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

  """0.0–1.0 ratio. Example: 0.8473."""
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
    """
    Submissions compared with each other: each top-level folder, ZIP or file
    of the upload is one student's submission. Null until parsing finishes.
    """
    totalSubmissions: Int
    """Source files (C/C++ and Python) parsed and fingerprinted."""
    totalFiles: Int
    """Files skipped (too large, not text, unreadable)."""
    skippedFiles: Int
    """
    Fingerprints of the starter code, removed from every submission. Null when
    no starter code was uploaded.
    """
    baseCodeFingerprints: Int
    """
    Fingerprints removed because more submissions share them than the
    common-code limit allows (boilerplate, code with one way to write it).
    """
    commonFingerprints: Int
  }

  """
  A pair of submissions flagged as structurally similar.
  Populated after the hash worker completes COMPARING stage.
  """
  type SuspiciousPair {
    pairId: ID!
    jobId: ID!
    """Name of submission A (a top-level folder or ZIP of the upload, or a lone file)."""
    fileAName: String
    """Name of submission B."""
    fileBName: String
    """
    2|A∩B| / (|A|+|B|) of the two submissions' fingerprints, after the starter
    code and common code are removed. Pairs are flagged on it.
    """
    similarityScore: SimilarityScore
    """|A∩B| / min(|A|, |B|): how much of the smaller submission is in the other."""
    containmentScore: SimilarityScore
    """Fingerprints the two submissions share (|A∩B|)."""
    sharedFingerprints: Int
    """Files of submission A, in the order of its document."""
    filesA: [String!]!
    """Files of submission B, in the order of its document."""
    filesB: [String!]!
    """Lines of submission A's document (its files one after another)."""
    linesA: Int
    """Lines of submission B's document."""
    linesB: Int
    """Lines of A's document inside a passage that matches B. The report has the passages."""
    matchedLinesA: Int
    """Lines of B's document inside a passage that matches A."""
    matchedLinesB: Int
    """LIKELY_PLAGIARISM | POSSIBLE_COINCIDENCE | INCONCLUSIVE. Null until the AI report is stored."""
    verdict: String
    """0.0–1.0 confidence of the verdict. Null until the AI report is stored."""
    confidence: Float
    """MinIO key of the report in the reports bucket (reports/{jobId}/{pairId}.json)."""
    forensicReportKey: String
    """
    True when a person should check the pair: it has no AI verdict, or it is
    very similar but the AI did not call it plagiarism, or a file looks like it
    addresses the AI grader. The report's review_reasons says which. False
    until the report is stored.
    """
    needsReview: Boolean!
    """
    True when the pair has no AI verdict of its own (no LLM configured or
    reachable, or beyond the job's LLM_MAX_PAIRS_PER_JOB most similar pairs);
    its verdict is then INCONCLUSIVE. Null until the report is stored.
    """
    isFallback: Boolean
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
    Similarity threshold for flagging pairs, 0.0 (flag everything) to 1.0
    (flag only identical submissions). Leave it out to use the hash worker's
    default (SUSPICIOUS_PAIR_THRESHOLD, 0.40: chosen on the calibration
    benchmark, see services/hash-worker/calibration).
    """
    similarityThreshold: Float

    """
    Optional label for the job (e.g., "CS101 Assignment 3").
    """
    label: String
  }


  """An instructor account. Accounts are made by an administrator (make create-user)."""
  type User {
    email: String!
    """instructor: sees the jobs they uploaded. admin: sees every job."""
    role: String!
  }


  # ── Mutations ─────────────────────────────────────────────────────────────────
  # Everything but login and logout needs a signed-in user (the session cookie
  # login sets); otherwise it fails with UNAUTHENTICATED.

  type Mutation {
    """
    Sign in: sets the HttpOnly session cookie (7 days). Fails with
    UNAUTHENTICATED for a wrong email or password, and TOO_MANY_ATTEMPTS after
    10 failures in 15 minutes.
    """
    login(email: String!, password: String!): User!

    """Sign out: ends the session and clears the cookie."""
    logout: Boolean!

    """
    Upload a ZIP file of code submissions (C, C++ or Python) for plagiarism analysis.

    The ZIP file is passed as a multipart form field named "file". Each
    top-level folder, ZIP or file in it is one student's submission. The
    starter code handed out with the assignment can go in a second field,
    "baseCode": a ZIP or one source file. Code from it is not counted
    as shared between students.

    This mutation:
    1. Streams the ZIP (and the starter code) to MinIO (never buffered in API memory)
    2. Writes PENDING status to Redis
    3. Produces a JOB_CREATED event to Kafka
    4. Returns immediately with the jobId — processing is asynchronous

    Use jobStatusUpdated subscription to track progress.
    """
    uploadSubmissions(input: UploadSubmissionsInput): Job!
  }


  # ── Queries ───────────────────────────────────────────────────────────────────

  type Query {
    """The signed-in user, or null."""
    me: User

    """
    Retrieve the current status of a job.
    Only its uploader (or an admin) sees it; for anyone else it is null, as
    for a job that doesn't exist.
    Returns null if the job does not exist or has expired (90 days after its
    last update, like its reports).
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
