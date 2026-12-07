# Codeguard Hash Worker

Finds suspicious pairs in a ZIP of C/C++ sources: tree-sitter AST tokens →
winnowed fingerprints → MinHash LSH candidates → exact Jaccard similarity.
Pairs at or above the job's threshold go to the ai-worker on the
`suspicious-pairs` topic.

## Local setup

Python 3.11. Each worker has its own virtualenv in `.venv`, where the repo's
Makefile looks for it.

```bash
cd services/hash-worker
python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"          # runtime deps + pytest and ruff
```

`requirements.txt` lists the runtime dependencies (what the Docker image
installs) and `requirements-dev.txt` adds the test and lint tools; they mirror
`pyproject.toml`, which `tests/unit/test_packaging.py` checks.

## Tests and lint

```bash
pytest tests/unit          # no infrastructure needed
ruff check .
```

The integration tests run against the docker compose infrastructure, through
the ports it publishes on this machine (MinIO 9000, Redis 6380, Kafka 9093;
`MINIO_ENDPOINT`, `REDIS_HOST`, `REDIS_PORT` and `KAFKA_BROKERS` override them).
If something isn't reachable they fail at once and say what to start.

```bash
make infra-up              # from the repo root: Kafka, MinIO, Redis + topics and buckets
pytest tests/integration
```

From the repo root, `make test-unit` and `make test-integration` run these
together with the other services' tests.

## Running it

In docker compose the worker runs `python main.py --kafka`: it consumes
`submissions` and hands flagged pairs to the ai-worker. To run the pipeline once
on a ZIP that is already in MinIO, without Kafka or the ai-worker (the job ends
COMPLETE with pairs but no reports):

```bash
# the ports docker compose publishes (these win over the service names in .env)
export MINIO_ENDPOINT=localhost:9000 REDIS_HOST=localhost REDIS_PORT=6380
python scripts/create_integration_fixtures.py      # uploads codeguard-submissions/test-integration.zip
python main.py --zip codeguard-submissions/test-integration.zip --job-id debug-001
```

`python scripts/benchmark.py --n 500` measures speed and recall on synthetic
files with planted clones.

## Layout

```text
services/hash-worker/
├── main.py              # entry point: --kafka (the service) or --zip (one-off run)
├── handler.py           # one JOB_CREATED event through the hash stage
├── kafka_client.py      # consumer/producer: retries, dead-letter topic, commits
├── minio_client.py      # streams C/C++ files out of the ZIP, ZIP-bomb limits
├── pipeline.py          # source → tokens → fingerprints, for a batch of files
├── ast_engine.py        # tree-sitter C++ tokenizer
├── winnowing.py         # winnowing fingerprints
├── lsh_index.py         # MinHash LSH candidate pairs
├── comparator.py        # exact Jaccard similarity over fingerprint sets
├── state.py             # job state in Redis (status hash + pub/sub)
├── scripts/             # benchmark and fixture ZIPs for manual runs
├── tests/
│   ├── unit/            # no infrastructure; Kafka, MinIO and Redis are mocks
│   └── integration/     # against the docker compose infrastructure
├── Dockerfile           # runtime image (requirements.txt only)
├── pyproject.toml       # package, dependencies, pytest and ruff config
├── requirements.txt     # runtime dependencies
└── requirements-dev.txt # + pytest, pytest-asyncio, ruff
```

The shared event contract, `shared/schemas.py`, is imported as `schemas`: the
Docker image copies it next to the modules, and in a checkout it is found by
walking up from this directory.
