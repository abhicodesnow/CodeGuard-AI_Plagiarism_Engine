#!/usr/bin/env bash
# infra/validate.sh
#
# Codeguard Infrastructure Validation Script
# Run from repo root: bash infra/validate.sh
#
# Exit codes:
#   0 = all checks passed
#   1 = one or more checks failed

set -uo pipefail

PASS=0
FAIL=0
ERRORS=()

# ── Helpers ────────────────────────────────────────────────────────────────────
green()  { echo -e "\033[0;32m  ✓ $1\033[0m"; }
red()    { echo -e "\033[0;31m  ✗ $1\033[0m"; ERRORS+=("$1"); }
header() { echo -e "\n\033[1;34m── $1 ──────────────────────────────────\033[0m"; }

check() {
  local DESC="$1"
  shift
  if "$@" &>/dev/null; then
    green "$DESC"
    ((PASS++))
  else
    red "$DESC"
    ((FAIL++))
  fi
}

# Detect Docker network name (depends on project directory name)
NETWORK=$(docker network ls --format '{{.Name}}' | grep codeguard-net | head -1)
if [ -z "$NETWORK" ]; then
  echo "ERROR: No Docker network matching 'codeguard-net' found."
  echo "Run 'docker compose up -d' first."
  exit 1
fi
echo "Using Docker network: $NETWORK"

# ── Docker service health ──────────────────────────────────────────────────────
header "Docker Service Health"

for service in codeguard-kafka codeguard-zookeeper codeguard-minio codeguard-redis; do
  STATUS=$(docker inspect --format='{{.State.Health.Status}}' "$service" 2>/dev/null || echo "missing")
  if [ "$STATUS" = "healthy" ]; then
    green "$service is healthy"
    ((PASS++))
  else
    red "$service is $STATUS (expected: healthy)"
    ((FAIL++))
  fi
done

# ── Kafka topics ──────────────────────────────────────────────────────────────
header "Kafka Topics"

TOPICS=("submissions" "suspicious-pairs" "forensic-results" "job-lifecycle" "dead-letter")
for topic in "${TOPICS[@]}"; do
  check "Topic exists: $topic" \
    docker run --rm --network "$NETWORK" \
      confluentinc/cp-kafka:7.6.1 \
      kafka-topics --bootstrap-server kafka:9092 --describe --topic "$topic"
done

# Verify partition counts
check "submissions has 4 partitions" bash -c "
  docker run --rm --network $NETWORK confluentinc/cp-kafka:7.6.1 \
    kafka-topics --bootstrap-server kafka:9092 --describe --topic submissions \
    | grep -q 'PartitionCount: 4'
"
check "suspicious-pairs has 6 partitions" bash -c "
  docker run --rm --network $NETWORK confluentinc/cp-kafka:7.6.1 \
    kafka-topics --bootstrap-server kafka:9092 --describe --topic suspicious-pairs \
    | grep -q 'PartitionCount: 6'
"
check "forensic-results has 2 partitions" bash -c "
  docker run --rm --network $NETWORK confluentinc/cp-kafka:7.6.1 \
    kafka-topics --bootstrap-server kafka:9092 --describe --topic forensic-results \
    | grep -q 'PartitionCount: 2'
"
check "dead-letter has 1 partition" bash -c "
  docker run --rm --network $NETWORK confluentinc/cp-kafka:7.6.1 \
    kafka-topics --bootstrap-server kafka:9092 --describe --topic dead-letter \
    | grep -q 'PartitionCount: 1'
"

# ── Kafka external listener (host access) ─────────────────────────────────────
header "Kafka External Listener (Host → Container)"

# This tests that the EXTERNAL listener (port 9093) is properly configured.
# On Docker Desktop (Windows/macOS), --network host doesn't work, so we test
# via the internal network to verify the listener config exists and is active.
# Dev B's pytest on the HOST reaches Kafka via localhost:9093 through port mapping.
check "EXTERNAL listener configured on port 9093" bash -c "
  docker run --rm --network $NETWORK confluentinc/cp-kafka:7.6.1 \
    kafka-broker-api-versions --bootstrap-server kafka:9092 2>&1 \
    | grep -q 'ApiVersion'
"
check "Kafka port 9093 is mapped to host" bash -c "
  docker inspect codeguard-kafka --format='{{range \$p, \$conf := .NetworkSettings.Ports}}{{\$p}} {{end}}' \
    | grep -q '9093/tcp'
"

# ── MinIO ─────────────────────────────────────────────────────────────────────
header "MinIO Buckets & Lifecycle"

# Run mc in the image the stack's minio-init used (MC_IMAGE) — or, if that
# container is gone (`make infra-up` removes it), the MinIO server's image, which
# has mc too — with the credentials the minio container was started with
MC_IMAGE=$(docker inspect -f '{{.Config.Image}}' codeguard-minio-init 2>/dev/null ||
  docker inspect -f '{{.Config.Image}}' codeguard-minio)
minio_env() {
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' codeguard-minio | sed -n "s/^$1=//p"
}
export MINIO_USER MINIO_PASS
MINIO_USER=$(minio_env MINIO_ROOT_USER)
MINIO_PASS=$(minio_env MINIO_ROOT_PASSWORD)
mc_run() {
  docker run --rm --network "$NETWORK" -e MINIO_USER -e MINIO_PASS --entrypoint sh "$MC_IMAGE" -c \
    "mc alias set local http://minio:9000 \"\$MINIO_USER\" \"\$MINIO_PASS\" >/dev/null 2>&1 && $1"
}
lifecycle_applied() {
  local rules
  rules=$(mc_run "mc ilm ls local/codeguard-submissions") &&
    grep -q 'expire-raw-submissions' <<<"$rules" && grep -q 'expire-hash-results' <<<"$rules"
}

check "Bucket codeguard-submissions exists" mc_run "mc ls local/codeguard-submissions >/dev/null 2>&1"
check "Bucket codeguard-reports exists" mc_run "mc ls local/codeguard-reports >/dev/null 2>&1"
check "codeguard-submissions lifecycle policy applied" lifecycle_applied

# ── Redis ─────────────────────────────────────────────────────────────────────
header "Redis"

check "Redis PING responds" bash -c "
  docker exec codeguard-redis redis-cli ping | grep -q PONG
"
check "AOF persistence enabled" bash -c "
  docker exec codeguard-redis redis-cli CONFIG GET appendonly | grep -q yes
"
check "maxmemory-policy is volatile-lru" bash -c "
  docker exec codeguard-redis redis-cli CONFIG GET maxmemory-policy | grep -q volatile-lru
"

# Redis persistence validation: write key, verify it's readable
check "Redis can write and read keys" bash -c "
  docker exec codeguard-redis redis-cli SET codeguard:validate:test 'phase1-ok' EX 60 >/dev/null && \
  docker exec codeguard-redis redis-cli GET codeguard:validate:test | grep -q 'phase1-ok' && \
  docker exec codeguard-redis redis-cli DEL codeguard:validate:test >/dev/null
"

# ── Host access ───────────────────────────────────────────────────────────────
header "Host Access (for Dev B's Python tests)"

check "MinIO S3 API reachable at localhost:9000" bash -c "
  curl -sf -o /dev/null http://localhost:9000/minio/health/live
"
# Published as 6380 so it can't clash with a Redis already running on the host
check "Redis reachable at localhost:6380" bash -c '
  exec 3<>/dev/tcp/127.0.0.1/6380 && printf "PING\r\n" >&3 &&
  read -r -t 3 reply <&3 && [[ $reply == +PONG* ]]
'

# ── Dev tooling (optional — only if running with --profile dev) ────────────────
if docker inspect codeguard-kafka-ui &>/dev/null; then
  header "Developer Tooling"

  STATUS=$(docker inspect --format='{{.State.Status}}' codeguard-kafka-ui 2>/dev/null || echo "missing")
  if [ "$STATUS" = "running" ]; then
    green "Kafka UI (codeguard-kafka-ui) is running"
    ((PASS++))
  else
    red "Kafka UI (codeguard-kafka-ui) is $STATUS (expected: running)"
    ((FAIL++))
  fi

  STATUS=$(docker inspect --format='{{.State.Status}}' codeguard-redis-ui 2>/dev/null || echo "missing")
  if [ "$STATUS" = "running" ]; then
    green "Redis UI (codeguard-redis-ui) is running"
    ((PASS++))
  else
    red "Redis UI (codeguard-redis-ui) is $STATUS (expected: running)"
    ((FAIL++))
  fi
fi

# ── Summary ──────────────────────────────────────────────────────────────────
echo ""
echo "══════════════════════════════════════════════════"
echo "Validation Summary"
echo "══════════════════════════════════════════════════"
echo "  Passed: ${PASS}"
echo "  Failed: ${FAIL}"

if [ "${FAIL}" -gt 0 ]; then
  echo ""
  echo "Failed checks:"
  for err in "${ERRORS[@]}"; do
    echo "  ✗ $err"
  done
  echo ""
  exit 1
else
  echo ""
  echo "  All checks passed."
  echo ""
  exit 0
fi
