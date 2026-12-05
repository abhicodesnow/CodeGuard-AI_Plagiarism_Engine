# services/ai-worker/Dockerfile
#
# Build from the REPO ROOT so the shared service contract can be copied in:
#   docker build -f services/ai-worker/Dockerfile .
# (docker-compose.yml does this.)
#
# The ai-worker is predominantly I/O bound — waiting on:
#   1. Kafka poll (fast, milliseconds)
#   2. MinIO GET for source code (fast, <1s)
#   3. LLM API call (SLOW — 5–30 seconds per pair)
#
# Because of (3), the worker is async throughout. asyncio lets a single
# process handle multiple in-flight LLM calls concurrently without threads.
# CPU usage is near-zero — the bottleneck is always the LLM API.

# ── Stage 1: Builder ──────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# confluent-kafka requires librdkafka C library + build tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    librdkafka-dev \
    && rm -rf /var/lib/apt/lists/*

COPY services/ai-worker/requirements.txt ./
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Stage 2: Runtime ──────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

WORKDIR /app

# Runtime-only: librdkafka shared library (no build tools)
RUN apt-get update && apt-get install -y --no-install-recommends \
    librdkafka1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local
COPY services/ai-worker/*.py ./
COPY shared/schemas.py ./

RUN useradd -m -u 1000 worker
USER worker

# Health check: verify the worker's imports resolve. A missing LLM key is not
# fatal — the worker logs a warning and stores INCONCLUSIVE fallback reports.
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python -c "import confluent_kafka, openai, minio, redis, networkx, schemas; print('ok')" || exit 1

# Kafka consumer mode (consumes 'suspicious-pairs')
CMD ["python", "main.py", "--kafka"]
