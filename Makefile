# Makefile
# Usage: make <target>
# Run 'make help' to list all targets.

.PHONY: help infra-up infra-down infra-reset infra-validate \
        dev-up dev-down logs-kafka logs-minio logs-redis \
        kafka-topics kafka-produce kafka-consume kafka-lag \
        redis-cli redis-flush redis-job \
        worker-build hash-shell calibrate \
        api-dev api-build api-logs \
        gql-health gql-upload gql-status create-user login \
        test-unit test-integration lint clean

# Detect Docker network name dynamically
NETWORK := $(shell docker network ls --format '{{.Name}}' 2>/dev/null | grep codeguard-net | head -1)

# Each Python service has its own virtualenv (see its README); use it when it
# exists, else whatever `python` is on PATH. Override with HASH_PY= / AI_PY=.
venv_python = $(firstword $(wildcard $(CURDIR)/$(1)/.venv/bin/python $(CURDIR)/$(1)/.venv/Scripts/python.exe) python)
HASH_PY ?= $(call venv_python,services/hash-worker)
AI_PY   ?= $(call venv_python,services/ai-worker)

# Where `docker compose up` publishes the infra on this machine
TEST_INFRA_ENV := MINIO_ENDPOINT=localhost:9000 REDIS_HOST=localhost REDIS_PORT=6380 KAFKA_BROKERS=localhost:9093

# ── Default target ─────────────────────────────────────────────────────────────
help:
	@echo ""
	@echo "Codeguard Development Commands"
	@echo "======================================================"
	@echo ""
	@echo "Infrastructure:"
	@echo "  make infra-up          Start Kafka, Zookeeper, MinIO, Redis; create topics + buckets"
	@echo "  make infra-down        Stop and remove all containers"
	@echo "  make infra-reset       Full teardown + restart (destroys volumes)"
	@echo "  make infra-validate    Run full infra validation suite"
	@echo ""
	@echo "Developer Tooling:"
	@echo "  make dev-up            Start infra + Kafka UI + Redis UI"
	@echo "  make dev-down          Stop everything including UI tools"
	@echo ""
	@echo "Kafka:"
	@echo "  make kafka-topics      List all topics with partition details"
	@echo "  make kafka-produce T=<topic>   Interactive producer for a topic"
	@echo "  make kafka-consume T=<topic>   Tail messages from beginning"
	@echo "  make kafka-lag         Show consumer group lag"
	@echo ""
	@echo "Redis:"
	@echo "  make redis-cli         Open interactive Redis CLI"
	@echo "  make redis-flush       DANGER: flush all Redis keys (dev only)"
	@echo "  make redis-job J=<id>  Show job status hash for a job ID"
	@echo ""
	@echo "Workers:"
	@echo "  make worker-build      Build the hash-worker and ai-worker images"
	@echo "  make hash-shell        Shell in a fresh hash-worker container (stack env)"
	@echo "  make calibrate         Precision/recall of the detector on the calibration benchmark"
	@echo ""
	@echo "Accounts (there is no sign-up):"
	@echo "  make create-user EMAIL=<address> [ADMIN=1] [RESET=1]   Make an instructor account (asks for the password)"
	@echo "  make login EMAIL=<address>   Sign in for gql-upload / gql-status"
	@echo ""
	@echo "API Gateway:"
	@echo "  make api-dev           Start API gateway in dev mode (tsx watch)"
	@echo "  make api-build         Build API gateway TypeScript"
	@echo "  make api-logs          Tail API gateway Docker logs"
	@echo "  make gql-health        Check API gateway health"
	@echo "  make gql-upload ZIP=<path> [BASE=<starter .zip/.cpp>]   Upload a ZIP via GraphQL"
	@echo "  make gql-status J=<job-id>   Query job status via GraphQL"
	@echo ""
	@echo "Testing:"
	@echo "  make test-unit         Unit tests of every service (no infra required)"
	@echo "  make test-integration  Python integration tests (run make infra-up first)"
	@echo "  make lint              ruff (workers), ESLint (web), tsc (gateway + web)"
	@echo ""
	@echo "Logs:"
	@echo "  make logs-kafka        Tail Kafka logs"
	@echo "  make logs-minio        Tail MinIO + init logs"
	@echo "  make logs-redis        Tail Redis logs"
	@echo ""

# ── Infrastructure ─────────────────────────────────────────────────────────────

infra-up:
	docker compose up -d --wait zookeeper kafka minio redis
	docker compose run --rm kafka-init
	docker compose run --rm minio-init
	@echo "✓ Infra is up (topics and buckets created). Run 'make infra-validate' to verify."

infra-down:
	docker compose --profile dev down

infra-reset:
	@echo "WARNING: This destroys all Kafka messages, MinIO objects, and Redis keys."
	docker compose --profile dev down -v
	$(MAKE) --no-print-directory infra-up
	@echo "✓ Infra reset complete."

infra-validate:
	@bash infra/validate.sh

dev-up: infra-up
	docker compose --profile dev up -d --wait kafka-ui redis-ui
	@echo ""
	@echo "✓ Dev stack is up."
	@echo "  Kafka UI:  http://localhost:8080"
	@echo "  Redis UI:  http://localhost:8081"
	@echo "  MinIO UI:  http://localhost:9001"

dev-down:
	docker compose --profile dev down

# ── Logs ───────────────────────────────────────────────────────────────────────

logs-kafka:
	docker compose logs kafka kafka-init -f --tail=50

logs-minio:
	docker compose logs minio minio-init -f --tail=50

logs-redis:
	docker compose logs redis -f --tail=50

# ── Kafka helpers ──────────────────────────────────────────────────────────────

kafka-topics:
	docker run --rm --network $(NETWORK) \
	  confluentinc/cp-kafka:7.6.1 \
	  kafka-topics --bootstrap-server kafka:9092 --describe

kafka-produce:
ifndef T
	$(error Usage: make kafka-produce T=<topic-name>)
endif
	docker run --rm -it --network $(NETWORK) \
	  confluentinc/cp-kafka:7.6.1 \
	  kafka-console-producer \
	    --broker-list kafka:9092 \
	    --topic $(T) \
	    --property "parse.key=true" \
	    --property "key.separator=:"

kafka-consume:
ifndef T
	$(error Usage: make kafka-consume T=<topic-name>)
endif
	docker run --rm -it --network $(NETWORK) \
	  confluentinc/cp-kafka:7.6.1 \
	  kafka-console-consumer \
	    --bootstrap-server kafka:9092 \
	    --topic $(T) \
	    --from-beginning \
	    --property "print.key=true" \
	    --property "print.timestamp=true"

kafka-lag:
	docker run --rm --network $(NETWORK) \
	  confluentinc/cp-kafka:7.6.1 \
	  kafka-consumer-groups \
	    --bootstrap-server kafka:9092 \
	    --describe \
	    --all-groups

# ── Redis helpers ─────────────────────────────────────────────────────────────

redis-cli:
	docker exec -it codeguard-redis redis-cli

redis-flush:
	@echo "WARNING: This deletes ALL Redis keys."
	docker exec codeguard-redis redis-cli FLUSHALL

redis-job:
ifndef J
	$(error Usage: make redis-job J=<job-id>)
endif
	@echo "Job status for: $(J)"
	docker exec codeguard-redis redis-cli HGETALL "job:$(J):status"

# ── Worker helpers ─────────────────────────────────────────────────────────────

worker-build:
	docker compose build hash-worker ai-worker
	@echo "✓ Worker images built."

hash-shell:
	docker compose run --rm hash-worker bash

# Labelled classes in services/hash-worker/calibration; no infra needed
calibrate:
	cd services/hash-worker && $(HASH_PY) scripts/calibrate.py

# ── Testing ───────────────────────────────────────────────────────────────────

test-unit:
	cd services/hash-worker && $(HASH_PY) -m pytest tests/unit -q --tb=short
	cd services/ai-worker && $(AI_PY) -m pytest tests/unit -q --tb=short
	pnpm --filter @codeguard/api-gateway test
	pnpm --filter @codeguard/web test

test-integration:
	cd services/hash-worker && $(TEST_INFRA_ENV) $(HASH_PY) -m pytest tests/integration -v --tb=short
	cd services/ai-worker && $(TEST_INFRA_ENV) $(AI_PY) -m pytest tests/integration -v --tb=short

lint:
	cd services/hash-worker && $(HASH_PY) -m ruff check .
	cd services/ai-worker && $(AI_PY) -m ruff check .
	pnpm lint
	pnpm typecheck

# ── API Gateway ───────────────────────────────────────────────────────────

api-dev:
	cd apps/api-gateway && pnpm dev

api-build:
	cd apps/api-gateway && pnpm build

api-logs:
	docker compose logs api-gateway -f --tail=50

# ── GraphQL helpers ──────────────────────────────────────────────────────

gql-health:
	curl -s http://localhost:4000/health | python3 -m json.tool

# One student per top-level folder (or ZIP) of ZIP; BASE is the starter code
# ── Accounts ─────────────────────────────────────────────────────────────

# Where `make login` keeps the session cookie for gql-upload / gql-status
COOKIES ?= $(HOME)/.codeguard-session

# Read without echo; piped in, so it is never part of a command line
create-user:
ifndef EMAIL
	$(error Usage: make create-user EMAIL=you@school.edu [ADMIN=1: sees every job] [RESET=1: new password])
endif
	@stty -echo 2>/dev/null; printf 'Password for $(EMAIL): '; read -r pw; stty echo 2>/dev/null; echo; \
	printf '%s' "$$pw" | docker compose exec -T api-gateway node dist/cli/create-user.js \
	  --email '$(EMAIL)' $(if $(ADMIN),--role admin) $(if $(RESET),--reset)

login:
ifndef EMAIL
	$(error Usage: make login EMAIL=you@school.edu)
endif
	@stty -echo 2>/dev/null; printf 'Password for $(EMAIL): '; read -r pw; stty echo 2>/dev/null; echo; \
	CG_EMAIL='$(EMAIL)' CG_PASSWORD="$$pw" python3 -c 'import json, os; print(json.dumps({"query": "mutation ($$e: String!, $$p: String!) { login(email: $$e, password: $$p) { email role } }", "variables": {"e": os.environ["CG_EMAIL"], "p": os.environ["CG_PASSWORD"]}}))' \
	| (umask 077 && curl -s -c '$(COOKIES)' -H 'Content-Type: application/json' --data @- http://localhost:4000/graphql) \
	| python3 -m json.tool

gql-upload:
ifndef ZIP
	$(error Usage: make gql-upload ZIP=/path/to/file.zip [BASE=/path/to/starter.zip|.cpp])
endif
	curl -s -b '$(COOKIES)' -X POST http://localhost:4000/graphql \
	  -F 'operations={"query":"mutation U { uploadSubmissions { jobId status message } }"}' \
	  -F "file=@$(ZIP);type=application/zip" \
	  $(if $(BASE),-F "baseCode=@$(BASE)") | python3 -m json.tool

gql-status:
ifndef J
	$(error Usage: make gql-status J=<job-id>)
endif
	curl -s -b '$(COOKIES)' -X POST http://localhost:4000/graphql \
	  -H "Content-Type: application/json" \
	  -d '{"query": "query { jobStatus(jobId: \"$(J)\") { jobId status progress message updatedAt } }"}' | \
	  python3 -m json.tool

# ── Cleanup ───────────────────────────────────────────────────────────────
clean:
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete 2>/dev/null || true
	@echo "✓ Cleaned Python caches."
