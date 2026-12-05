# Codeguard Hash Worker

C++ AST parsing, Winnowing fingerprinting, and pairwise Jaccard similarity comparison.

## Local Setup

### Option A: uv (recommended — 10× faster than pip)

```bash
pip install uv
cd services/hash-worker
uv venv .venv
.venv\Scripts\activate       # Linux/Mac: source .venv/bin/activate
uv pip install -e ".[dev]"
```

### Option B: standard pip

```bash
cd services/hash-worker
python -m venv .venv
.venv\Scripts\activate       # Linux/Mac: source .venv/bin/activate
pip install -e ".[dev]"
```

## Running Tests

### Unit tests (no Docker required)

```bash
pytest -m "not integration" -v
```

### Integration tests (requires running infra)

```bash
# First, start infrastructure from repo root:
# docker compose up -d

# The tests default to the ports docker compose publishes on the host
# (MinIO localhost:9000, Redis localhost:6380, Kafka localhost:9093);
# MINIO_ENDPOINT, REDIS_HOST, REDIS_PORT and KAFKA_BROKERS override them.
pytest -m integration -v
```

From the repo root, `make test-unit` and `make test-integration` run these together with the other services' tests.

## Project Structure

```
services/hash-worker/
├── Dockerfile              # Multi-stage production build
├── pyproject.toml           # Dependencies + tool config
├── requirements.txt         # Flat deps for Docker builds
├── README.md
├── src/
│   ├── main.py              # Kafka consumer loop (Phase 2)
│   ├── ast_engine.py        # Tree-sitter C++ tokenizer
│   ├── winnowing.py         # Winnowing fingerprint generator
│   └── comparator.py        # Pairwise Jaccard similarity
└── tests/
    ├── conftest.py          # Shared fixtures (MinIO, Redis, ZIP factory)
    ├── unit/                # No infra needed
    └── integration/         # Requires docker compose up
```
