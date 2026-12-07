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
#
# Every dependency ships a prebuilt wheel for linux/amd64 and linux/arm64
# (confluent-kafka's wheels bundle librdkafka), so the image needs no compiler
# and no system packages. --only-binary keeps it that way: a dependency without
# a wheel fails the build at this step instead of attempting a source build.

FROM python:3.11-slim

WORKDIR /app

# Runtime dependencies only (tests and linters are in requirements-dev.txt)
COPY services/ai-worker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt

# Application modules + the shared contract (imported as `schemas`)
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
