# CodeGuard

Distributed plagiarism detection system for C, C++ and Python code submissions.

[![CI](https://github.com/abhicodesnow/CodeGuard-AI_Plagiarism_Engine/actions/workflows/ci.yml/badge.svg)](https://github.com/abhicodesnow/CodeGuard-AI_Plagiarism_Engine/actions/workflows/ci.yml)

Python 3.11 · Node 20 · TypeScript · Kafka · MinIO · Redis · [MIT license](LICENSE)

## How it works

Upload a ZIP of a class's C, C++ or Python submissions, and optionally the starter code handed out with the assignment, and CodeGuard finds the students whose code looks copied.

- **One submission per student.** Each top-level folder of the ZIP (or ZIP inside it, or file on its own) is one student's submission. Its files are compared together, so a student's own files are never compared with each other, and a copy split across several files still matches.
- **Structure, not text.** The hash-worker parses every file with tree-sitter and fingerprints its AST tokens, so renamed variables, changed comments and reformatting don't hide a copy.
- **Shared code that isn't copying is left out.** The starter code's fingerprints are removed, and so is code so many submissions share that it must be boilerplate.
- **Every pair is scored exactly.** Similarity, 2|A∩B| / (|A| + |B|), decides the flag (at 0.40 by default). Containment, how much of the smaller submission is in the other, is reported alongside it.

Flagged pairs go to the ai-worker, which asks an LLM for a forensic report on each pair, judged on that pair's own code: is it plagiarism, and which obfuscations (renamed variables, reordered code, …) were used. The most similar pairs go first, up to `LLM_MAX_PAIRS_PER_JOB` per job; a pair without an AI verdict (beyond that limit, or when the LLM is unreachable) is flagged for human review instead of borrowing another pair's verdict. Instructors sign in with accounts an administrator makes: a job, its pairs and its reports are visible only to the instructor who uploaded it (and to administrators). The web UI follows the job live, then shows the flagged pairs as a graph. A pair's report shows the two submissions side by side, with the matching passages highlighted.

On a labelled benchmark of five assignments (41 submissions, 14 copies) the defaults flag 13 of the 14 copies and no independent pair, with or without starter code. The defaults were tuned on the four C++ assignments; the Python one was added afterwards, and all three of its copies are flagged. The corpus is small and synthetic, so treat that as a regression check, not a promise: [services/hash-worker/calibration](services/hash-worker/calibration/README.md) has the details, and `make calibrate` reruns it.

## Architecture

```mermaid
flowchart TB
    U(["Instructor"]) -->|"ZIP + starter code"| W["web<br/>Next.js"]
    W -->|"GraphQL: upload, job status"| G["api-gateway<br/>Node · GraphQL"]

    G -->|"store ZIP"| M[("MinIO<br/>ZIPs · results · reports")]
    G -->|"job state"| R[("Redis<br/>job status · pub/sub")]
    G --> T1[["submissions"]]

    T1 --> H["hash-worker<br/>tree-sitter AST · winnowing<br/>starter + boilerplate removal"]
    H -->|"read ZIP, write results"| M
    H -->|"progress"| R
    H --> T2[["suspicious-pairs"]]

    T2 --> A["ai-worker<br/>async, rate-limited"]
    A <-->|"forensic prompt / verdict"| L["LLM<br/>OpenAI-compatible API"]
    A -->|"reports"| M
    A -->|"verdicts, progress"| R

    R -.->|"live updates"| G
    W -->|"report + matched passages"| M
    H -.->|"poison messages"| DLQ[["dead-letter"]]
    A -.-> DLQ
```

Kafka topics are drawn as `[[ ]]`. Each stage is a separate consumer group, so the hash-workers and ai-workers scale independently; a message is committed only after its work is stored, so a crashed worker's job is redelivered, not lost.

## Screenshots

**Upload** a ZIP of the class's submissions, and optionally the starter code:

![Upload page](docs/screenshots/upload.png)

**The job page** follows the scan live, then draws every flagged pair as an edge coloured by the AI's verdict:

![Job page with the graph of flagged pairs](docs/screenshots/job-graph.png)

**A pair's report**: the LLM's verdict, confidence and the obfuscations it found, with the matching passages highlighted side by side. Here `i` became `k` and `sum` became `total`, and the copy was still caught:

![Forensic report with the matching passages highlighted](docs/screenshots/report.png)

## Prerequisites

To run the stack:

- Docker with Compose v2: `docker compose version`

To develop and run the tests, also:

- Node 20 or later: `node --version`
- pnpm 10, the version `package.json` pins: `corepack enable` installs it for you
- Python 3.11: `python3.11 --version`

## Quick start

The whole stack (infra, gateway, both workers and the web UI) runs in Docker.

1. Clone the repo
```bash
git clone https://github.com/abhicodesnow/CodeGuard-AI_Plagiarism_Engine.git
cd CodeGuard-AI_Plagiarism_Engine
```
2. Create `.env` and set `LLM_API_KEY` (any OpenAI-compatible API; see the table below). Without a key the pipeline still runs, and every report is an INCONCLUSIVE fallback.
```bash
cp .env.example .env
```
3. Build and start everything. The first build takes a few minutes longer: MinIO no longer publishes images, so compose builds the MinIO server and client from source ([infra/minio/Dockerfile](infra/minio/Dockerfile)). The "pull access denied for codeguard-minio" line just before that build is expected.
```bash
docker compose up -d --build
```
4. Check that the services are up. `kafka-init` and `minio-init` exit once they've created the topics and buckets.
```bash
docker compose ps
```
5. Make your account. There is no sign-up: an administrator makes every instructor's account (`ADMIN=1` sees every job, an instructor only the ones they uploaded; `RESET=1` sets a new password and signs the account out everywhere). The password is asked for, not typed on the command line.
```bash
make create-user EMAIL=you@school.edu ADMIN=1
```
6. Open http://localhost:3000 and sign in. If the assignment came with starter code, choose it first (a ZIP or one source file). Then upload a ZIP with one folder (or ZIP) per student; `.c .cc .cpp .cxx .h .hpp .py` files are compared and anything else is skipped. The job page shows progress, then a graph of suspicious pairs. Click an edge to open its report with the matching code highlighted.

   To try it on a sample class of six students, one of whom copied another:
   ```bash
   python3 services/hash-worker/scripts/create_integration_fixtures.py --out class.zip --starter-out starter.cpp
   ```

For development (gateway hot reload, worker code mounted from the host):
```bash
pnpm dev
```

## Environment variables

Set these in `.env`; `docker compose` passes them to the services. The service host names (`kafka`, `redis`, `minio`) are set by `docker-compose.yml`.

| Variable | Used by | Default | Description |
|---|---|---|---|
| LLM_API_KEY | ai-worker | _(empty)_ | API key for an OpenAI-compatible chat-completions API. `OPENAI_API_KEY` also works. Empty → fallback reports |
| LLM_API_URL | ai-worker | https://api.openai.com/v1 | API **base** URL, e.g. `https://api.groq.com/openai/v1`. `OPENAI_BASE_URL` also works |
| LLM_MODEL | ai-worker | gpt-4o-mini | Model name. `OPENAI_MODEL` also works |
| LLM_MAX_CONCURRENT | ai-worker | 5 | Max concurrent LLM requests |
| LLM_REQUESTS_PER_SECOND | ai-worker | 5 | LLM request rate limit |
| LLM_MAX_SOURCE_CHARS | ai-worker | 4000 | Characters of each submission sent to the LLM: all of it when it fits, else its matching passages with a few lines around each |
| REPORT_SOURCE_CHARS | ai-worker | 20000 | Characters of each submission a report keeps for the side-by-side view. Matches past the cut aren't highlighted |
| LLM_REVIEW_SIMILARITY | ai-worker | 0.9 | Pairs at least this similar whose verdict isn't LIKELY_PLAGIARISM are flagged "needs review" (as are pairs whose code seems to address the AI reviewer) |
| LLM_MAX_PAIRS_PER_JOB | ai-worker | 50 | LLM calls per job, the most similar pairs first. The rest get no AI verdict and are flagged "needs review". 0: no limit |
| MINIO_ACCESS_KEY | all | codeguard | MinIO access key (also the MinIO root user) |
| MINIO_SECRET_KEY | all | codeguard-secret-change-in-prod | MinIO secret key (also the MinIO root password) |
| MINIO_IMAGE / MC_IMAGE | compose | codeguard-minio, built from `infra/minio` | Images for the `minio` and `minio-init` services. Set both to use MinIO images you already have (`minio-init` needs one with `mc`) |
| SUSPICIOUS_PAIR_THRESHOLD | hash-worker | 0.40 | Similarity at which a pair of submissions is flagged, for jobs that don't set `similarityThreshold` (the web UI doesn't) |
| WINNOW_K / WINNOW_W | hash-worker | 12 / 6 | Fingerprint k-gram length and winnowing window. Changing them changes every score |
| COMMON_CODE_FRACTION / COMMON_CODE_MIN_SUBMISSIONS | hash-worker | 0.3 / 5 | A fingerprint in more submissions than max(30% of them, 5) is common code and ignored. A fraction of 0 turns this off |
| MIN_SHARED_FINGERPRINTS | hash-worker | 10 | Pairs sharing fewer fingerprints are never flagged |
| MAX_SUBMISSIONS | hash-worker | 5000 | An upload with more submissions fails |
| MAX_FILE_BYTES | hash-worker | 500000 | Files larger than this are skipped |
| MAX_JOB_ATTEMPTS | hash-worker | 5 | A job whose hash stage was cut short this many times (worker crashes) is FAILED |
| MAX_ZIP_BYTES | hash-worker | 1073741824 (1 GiB) | Largest ZIP the worker downloads |
| MAX_ZIP_ENTRIES | hash-worker | 50000 | Most entries a ZIP may list |
| MAX_ZIP_SOURCE_BYTES | hash-worker | 209715200 (200 MiB) | Most source code decompressed per job |
| MAX_ZIP_RATIO | hash-worker | 100 | A source entry of 64 MiB or more that compresses better than this is a ZIP bomb: the job fails |
| MAX_NESTED_ZIP_BYTES | hash-worker | 67108864 (64 MiB) | A larger ZIP inside the ZIP is skipped |
| KAFKA_MAX_POLL_INTERVAL_MS | hash-worker | 3600000 | Longest one job may run before Kafka hands it to another worker |
| API_MAX_UPLOAD_SIZE_MB | api-gateway | 500 | Largest upload accepted (413 above it) |
| MINIO_PART_SIZE_MB | api-gateway | 8 | Uploads stream to MinIO in parts of this size (min 5): the memory one upload holds |
| CORS_ORIGIN | api-gateway | http://localhost:3000 | Origin allowed to call the gateway (with the session cookie) |
| GATEWAY_INTERNAL_URL | web (runtime) | http://localhost:4000/graphql | Where the web server asks the gateway whether the visitor may see a report (compose: http://api-gateway:4000/graphql) |
| NEXT_PUBLIC_API_URL / _WS_URL / _UPLOAD_URL | web (build time) | http://localhost:4000/graphql (ws:// for WS) | Gateway URLs the **browser** calls |
| BIND_HOST | compose | 127.0.0.1 | Interface the published ports listen on. `0.0.0.0` exposes Kafka, Redis and MinIO too: change the MinIO credentials first |

Running a service directly on your machine instead: use the published ports (`KAFKA_BROKERS=localhost:9093`, `REDIS_HOST=localhost`, `REDIS_PORT=6380`, `MINIO_ENDPOINT=localhost`).

## Project structure

```text
CodeGuard/
├── apps/
│   ├── web/               # Next.js frontend
│   └── api-gateway/       # GraphQL API, Kafka producer, MinIO upload
├── services/
│   ├── hash-worker/       # AST fingerprints, submissions, filters, exact scoring, calibration
│   └── ai-worker/         # LLM forensic analysis, report storage
├── shared/
│   ├── schemas.py         # The event contract for the Python workers
│   └── types/             # ...and the same contract as TypeScript types
├── infra/                 # Kafka topics, the MinIO image and buckets, Redis config, validate.sh
├── scripts/smoke_test.py  # Uploads a sample class to a running stack and checks the results
└── .github/workflows/     # CI
```

Each worker's README covers its setup and code: [hash-worker](services/hash-worker/README.md), [ai-worker](services/ai-worker/README.md).

## Running the workers manually

Each worker runs from its own virtualenv (see its README), against the infrastructure docker compose publishes on this machine:

```bash
make infra-up    # Kafka, MinIO, Redis + topics and buckets
export KAFKA_BROKERS=localhost:9093 MINIO_ENDPOINT=localhost:9000 REDIS_HOST=localhost REDIS_PORT=6380
```

hash-worker, once on a ZIP that's already in MinIO (no Kafka; the job ends COMPLETE with pairs but no AI reports):

```bash
cd services/hash-worker
python scripts/create_integration_fixtures.py      # uploads a sample class and its starter code
python main.py --zip codeguard-submissions/test-integration.zip --base test-integration-base.cpp --job-id debug-001
```

ai-worker, consuming the `suspicious-pairs` topic (it has no single-pair mode). If the stack's ai-worker container is running, stop it first (`docker compose stop ai-worker`), or the two split the topic's partitions:

```bash
cd services/ai-worker
python main.py --kafka
```

## Running tests

```bash
# Unit tests of every service: hash-worker, ai-worker, api-gateway, web (no infrastructure needed)
make test-unit

# Python integration tests: they need Kafka, MinIO and Redis, with the topics and buckets
make infra-up
make test-integration

# ruff for the workers, ESLint for the web app, tsc for the gateway and web app
make lint

# Precision and recall of the detector on the labelled calibration classes
make calibrate

# The whole stack: upload a ZIP, follow the job to COMPLETE, check its pairs and reports.
# It signs in as an instructor; with a second one it also checks they can't see the job.
docker compose up -d --build --wait
make create-user EMAIL=smoke@example.com
CODEGUARD_EMAIL=smoke@example.com CODEGUARD_PASSWORD=... python3 scripts/smoke_test.py
```

Each Python service has its own virtualenv (`services/<service>/.venv`, set up as in its README); the Makefile uses it when it exists. Integration tests reach the infra through the ports docker compose publishes (Redis on 6380, Kafka on 9093, MinIO on 9000), and fail straight away, saying what to start, if they can't. The smoke test uploads the sample class with its starter code and expects exactly the one copy to be flagged. Without an LLM key it still passes: it checks that every pair gets a verdict and a report, not what the verdict is.

## Continuous integration

GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs on every push and pull request:

| Job | Runs |
|---|---|
| hash-worker, ai-worker · lint + unit tests | `pip install -e ".[dev]"`, `ruff check .`, `pytest tests/unit`; for the hash-worker also `scripts/calibrate.py --check` (fails if precision or recall drops) |
| api-gateway + web | `pnpm install --frozen-lockfile`, lint, typecheck, tests, `pnpm build` |
| Python integration tests | `make infra-up`, `make test-integration` |
| Docker stack | `docker compose build`, `docker compose up --wait`, `infra/validate.sh`, `scripts/smoke_test.py` |

## Job state machine

```mermaid
graph TD
    PENDING --> EXTRACTING
    EXTRACTING --> PARSING
    PARSING --> HASHING
    HASHING --> COMPARING
    COMPARING --> AI_ANALYSIS
    AI_ANALYSIS --> COMPLETE
    PENDING --> FAILED
    EXTRACTING --> FAILED
    PARSING --> FAILED
    HASHING --> FAILED
    COMPARING --> FAILED
    AI_ANALYSIS --> FAILED
```

```text
PENDING → EXTRACTING → PARSING → HASHING → COMPARING → AI_ANALYSIS → COMPLETE
                                                                    ↘ FAILED
```

| State | Set by | Meaning |
|---|---|---|
| PENDING | api-gateway | Job created and enqueued |
| EXTRACTING | hash-worker | Reading the ZIP (and the starter code) from MinIO |
| PARSING | hash-worker | Extracting AST tokens |
| HASHING | hash-worker | Fingerprinting each submission |
| COMPARING | hash-worker | Removing starter and common code, scoring every pair of submissions |
| AI_ANALYSIS | hash-worker | Pairs handed to the ai-worker; progress 70→99% as reports are stored |
| COMPLETE | ai-worker (hash-worker if no pairs) | Every suspicious pair has a report |
| FAILED | Any | Unrecoverable error occurred |

## Kafka topics

| Topic | Producer | Consumer | Purpose |
|---|---|---|---|
| submissions | api-gateway | hash-worker | New ZIP uploaded |
| suspicious-pairs | hash-worker | ai-worker | Pairs needing AI analysis (keyed by jobId) |
| forensic-results | hash-worker | none yet | Hash stage finished (results JSON location) |
| job-lifecycle | none yet | none yet | Reserved. Live job status goes through Redis (`job:{id}:status` + pub/sub) |
| dead-letter | hash-worker, ai-worker | none | Messages that failed permanently |
