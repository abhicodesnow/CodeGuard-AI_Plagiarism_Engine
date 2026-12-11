# Codeguard AI Worker

Writes a forensic report for every suspicious pair the hash-worker flags. It
consumes `suspicious-pairs`, groups closely related pairs, asks an LLM (any
OpenAI-compatible chat-completions API) about the most similar pair of each
group, stores one report per pair in MinIO (`reports/{jobId}/{pairId}.json`) and
marks the job COMPLETE once every pair has one. Without an LLM key it still runs
and stores INCONCLUSIVE fallback reports. The LLM settings are in the root
README's environment table.

A pair is two students' submissions, each one document of all its files (see
the hash-worker README). When a submission is longer than `LLM_MAX_SOURCE_CHARS`,
the LLM is shown the passages the hash-worker matched, with a few lines around
each, rather than just the start. The report stores the hash-worker's findings
(similarity, containment, the matching line ranges) with both documents, which
the web UI shows side by side.

## Local setup

Python 3.11, with its own virtualenv in `.venv` (where the repo's Makefile looks):

```bash
cd services/ai-worker
python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"          # runtime deps + pytest, httpx and ruff
```

`requirements.txt` (runtime, what the Docker image installs) and
`requirements-dev.txt` (+ test and lint tools) mirror `pyproject.toml`;
`tests/unit/test_packaging.py` checks that they agree.

## Tests and lint

```bash
pytest tests/unit          # no infrastructure; the LLM, Kafka, MinIO and Redis are mocks
ruff check .
```

`tests/integration` needs Redis from the docker compose stack (`make infra-up`
from the repo root; it is reached on localhost:6380, `REDIS_HOST`/`REDIS_PORT`
override that). `make test-unit` / `make test-integration` run everything.

## Layout

```text
services/ai-worker/
├── main.py              # entry point: python main.py --kafka
├── kafka_client.py      # consumer loop: batches per job, restart-safe commits
├── handler.py           # one batch of pairs: dedupe → LLM → reports → job progress
├── deduplicator.py      # groups closely related pairs (transitive closure)
├── forensic_analyst.py  # the LLM call: prompt, response parsing, fallbacks
├── rate_limiter.py      # token bucket for the LLM request rate
├── review.py            # flags pairs a person should check (prompt injection, …)
├── report_store.py      # reports in MinIO, verdicts and progress in Redis
├── tests/
│   ├── unit/
│   └── integration/
├── Dockerfile           # runtime image (requirements.txt only)
├── pyproject.toml       # package, dependencies, pytest and ruff config
├── requirements.txt
└── requirements-dev.txt
```
