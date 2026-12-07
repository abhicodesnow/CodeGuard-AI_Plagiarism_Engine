# services/hash-worker/Dockerfile
#
# Build from the REPO ROOT so the shared service contract can be copied in:
#   docker build -f services/hash-worker/Dockerfile .
# (docker-compose.yml does this.)
#
# Every dependency, tree-sitter included, ships a prebuilt wheel for
# linux/amd64 and linux/arm64, so the image needs no compiler and no system
# packages. --only-binary keeps it that way: a dependency without a wheel fails
# the build at this step instead of attempting a source build.

FROM python:3.11-slim

WORKDIR /app

# Runtime dependencies only (tests and linters are in requirements-dev.txt)
COPY services/hash-worker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt

# Application modules + the shared contract (imported as `schemas`)
COPY services/hash-worker/*.py ./
COPY shared/schemas.py ./

# Non-root user — never run app code as root, even in Docker
RUN useradd -m -u 1000 worker
USER worker

# Healthcheck: verify the worker's imports still resolve
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
  CMD python -c "import kafka, tree_sitter, schemas; print('ok')" || exit 1

# Kafka consumer mode (consumes 'submissions', produces 'suspicious-pairs')
CMD ["python", "main.py", "--kafka"]
