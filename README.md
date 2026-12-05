# CodeGuard

Distributed plagiarism detection system for C++ code submissions.

[Python 3.11] | [Node 20] | [TypeScript] | [Kafka] | [MinIO] | [Redis] | [License: MIT]

## How it works

CodeGuard is a distributed plagiarism detection system that receives ZIP archives of C++ files, parses them into AST token sequences to compute MinHash fingerprints, pre-filters similarities with LSH, and verifies exact Jaccard scores. The most suspicious code pairs are then routed to an LLM for forensic obfuscation analysis before the final report is surfaced to the frontend.

```mermaid
graph LR
    A[ZIP upload] --> B[api-gateway]
    B --> C[MinIO]
    B --> D[Kafka]
    D --> E[hash-worker]
    E --> F[suspicious-pairs topic]
    F --> G[ai-worker]
    G --> H[forensic report]
    H --> I[frontend]
```

```text
ZIP upload → api-gateway → MinIO → Kafka → hash-worker → suspicious-pairs topic → ai-worker → forensic report → frontend
```

## Prerequisites

- git: `git --version`
- node >= 20: `node --version`
- pnpm >= 9: `pnpm --version`
- python 3.11: `python3.11 --version`
- docker: `docker --version`
- docker compose v2: `docker compose version`

## Quick start

The whole stack (infra, gateway, both workers and the web UI) runs in Docker.

1. Clone the repo
```bash
git clone <repo-url>
```
2. Create `.env` and set `LLM_API_KEY` (any OpenAI-compatible API; see the table below). Without a key the pipeline still runs, and every report is an INCONCLUSIVE fallback.
```bash
cp .env.example .env
```
3. Build and start everything
```bash
docker compose up -d --build
```
4. Check that the services are up. `kafka-init` and `minio-init` exit once they've created the topics and buckets.
```bash
docker compose ps
```
5. Open http://localhost:3000 and upload a ZIP of `.cpp` files. The job page shows progress, then a graph of suspicious pairs. Click an edge to open its forensic report.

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
| LLM_MAX_SOURCE_CHARS | ai-worker | 4000 | Characters of each file sent to the LLM |
| MINIO_ACCESS_KEY | all | codeguard | MinIO access key (also the MinIO root user) |
| MINIO_SECRET_KEY | all | codeguard-secret-change-in-prod | MinIO secret key (also the MinIO root password) |
| MINIO_IMAGE / MC_IMAGE | compose | minio/minio, minio/mc | Images for the `minio` and `minio-init` services |
| SUSPICIOUS_PAIR_THRESHOLD | hash-worker | 0.6 | Jaccard threshold for jobs that don't set one (the web UI sends 0.70) |
| LSH_THRESHOLD | hash-worker | 0.5 | LSH pre-filter similarity threshold |
| LSH_NUM_PERM | hash-worker | 128 | Number of MinHash permutations |
| MAX_FILE_BYTES | hash-worker | 500000 | Files larger than this are skipped |
| CORS_ORIGIN | api-gateway | http://localhost:3000 | Origin allowed to call the gateway |
| NEXT_PUBLIC_API_URL / _WS_URL / _UPLOAD_URL | web (build time) | http://localhost:4000/graphql (ws:// for WS) | Gateway URLs the **browser** calls |

Running a service directly on your machine instead: use the published ports (`KAFKA_BROKERS=localhost:9093`, `REDIS_HOST=localhost`, `REDIS_PORT=6380`, `MINIO_ENDPOINT=localhost`).

## Project structure

```text
CodeGuard/
├── apps/
│   ├── web/               # Next.js frontend
│   └── api-gateway/       # GraphQL API, Kafka producer, MinIO upload
├── services/
│   ├── hash-worker/       # AST extraction, fingerprinting, LSH comparison
│   └── ai-worker/         # LLM forensic analysis, report storage
├── shared/types/          # Shared TypeScript event types
└── infra/                 # Kafka, MinIO, Redis init scripts
```

## Running the workers manually

```bash
# hash-worker — process a ZIP directly
cd services/hash-worker
python main.py --zip CodeGuard-submissions/test.zip --job-id debug-001

# ai-worker — consumes the suspicious-pairs topic (no single-pair mode)
cd services/ai-worker
python main.py --kafka
```

## Running tests

```bash
# Algorithm unit tests (no infra needed)
cd services/hash-worker
pytest test_algo.py test_phase1.py -v

# Integration tests (requires docker compose up)
pytest test_phase2.py -m integration -v

# TypeScript typecheck
pnpm typecheck
```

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
| EXTRACTING | hash-worker | Unzipping files from MinIO |
| PARSING | hash-worker | Extracting AST tokens |
| HASHING | hash-worker | Computing LSH fingerprints |
| COMPARING | hash-worker | Running Jaccard comparisons |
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
