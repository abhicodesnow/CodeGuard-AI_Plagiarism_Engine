# Codeguard Hash Worker

Finds the students whose code looks copied in a ZIP of C/C++ or Python submissions:
tree-sitter AST tokens → winnowed fingerprints per submission → starter code and
common code removed → every pair of submissions scored exactly. Pairs at or above
the job's threshold go to the ai-worker on the `suspicious-pairs` topic, with
the line ranges that match.

## How a job is compared

**Submissions.** Each top-level folder of the ZIP is one student's submission
(a folder that wraps everything, like `hw3/`, is looked through). A ZIP inside
the ZIP is a folder of the same name, one level deep, and a file at the top
level is a submission of its own. A submission's files are compared together,
never with each other: a student's own two copies of a file can't be flagged,
and a copy split into several files still matches. Each submission becomes one
*document*, its files one after another under `// ===== path =====` header
lines; line numbers in a pair's matches refer to it.

**Fingerprints.** Every file is parsed with tree-sitter. Its tokens are the
syntax node types, so names, literals and layout don't matter, and comments are
left out. Hashes of every k = 12 tokens are winnowed (window w = 6) into the
file's fingerprints, each with the lines it came from.

**Filters.** Two kinds of shared code are not evidence of copying:

- *Starter code*, uploaded with the job (JOB_CREATED's `baseCodeKey`: a ZIP or
  one source file). Its fingerprints are removed from every submission.
- *Common code*: a fingerprint in more submissions than
  max(30% of them, 5), and always one that every submission has. With fewer
  than 3 submissions nothing is common. The price: a group of copiers larger
  than that limit is treated as common code too (see
  [calibration/README.md](calibration/README.md)).

**Scores.** For every two submissions A and B, with what is left:

- *similarity* = 2|A∩B| / (|A| + |B|) — pairs are flagged on it, at the job's
  threshold (0.40 by default) and with at least 10 shared fingerprints;
- *containment* = |A∩B| / min(|A|, |B|) — reported with it: how much of the
  smaller submission is in the other.

All pairs are scored in one sparse matrix product, so no candidate pre-filter
can drop a disguised copy.

**Matches.** For a flagged pair, shared fingerprints that follow each other in
both documents are chained into passages: line ranges of A that match line
ranges of B. The report shows them side by side.

The defaults were chosen on a labelled benchmark of four C++ assignments; a
fifth, in Python, was added afterwards. On all five: precision 1.00 and recall
0.93 (13 of 14 copies) on whole classes, with or without starter code.
[calibration/README.md](calibration/README.md) has the numbers, how the defaults
were chosen, and what the benchmark doesn't cover. Run it with
`python scripts/calibrate.py` (`--check` runs in CI).

## Settings

Environment variables (`.env.example` at the repo root lists them all):

| Variable | Default | Meaning |
|---|---|---|
| SUSPICIOUS_PAIR_THRESHOLD | 0.40 | Similarity at which a pair is flagged, for jobs that don't set `similarityThreshold` |
| WINNOW_K / WINNOW_W | 12 / 6 | k-gram length and winnowing window. Changing them changes every score |
| COMMON_CODE_FRACTION | 0.3 | Share of the submissions a fingerprint may be in before it is common code. 0 turns the filter off |
| COMMON_CODE_MIN_SUBMISSIONS | 5 | ...but it may always be in this many (fewer than all) |
| MIN_SHARED_FINGERPRINTS | 10 | Pairs sharing fewer fingerprints are never flagged |
| MAX_SUBMISSIONS | 5000 | An upload with more submissions fails |
| MAX_FILE_BYTES | 500000 | Larger source files are skipped |
| MAX_NESTED_ZIP_BYTES | 67108864 (64 MiB) | A larger ZIP inside the ZIP is skipped |
| MAX_ZIP_BYTES, MAX_ZIP_ENTRIES, MAX_ZIP_SOURCE_BYTES, MAX_ZIP_RATIO | see `.env.example` | ZIP-bomb limits. The entries of the ZIPs inside count towards MAX_ZIP_ENTRIES |
| MAX_JOB_ATTEMPTS | 5 | A job whose hash stage was cut short this many times is FAILED |

After changing a detection setting, `python scripts/calibrate.py` shows what it
does to precision and recall.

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
# uploads a class of six students (test-integration.zip) and its starter code
python scripts/create_integration_fixtures.py
python main.py --zip codeguard-submissions/test-integration.zip \
    --base test-integration-base.cpp --job-id debug-001
```

That flags alice–bob, the one copy. Without `--base`, dave–erin is flagged too:
all they share is the starter code. `create_integration_fixtures.py --out
class.zip --starter-out starter.cpp` writes the two files instead, to upload in
the web UI. `scripts/create_edge_case_zip.py --case <name>` uploads unusual
classes (a ring of copiers, ZIPs in the ZIP, no source files at all, ...) and prints
what each job should end with.

`python scripts/benchmark.py --n 500` times the pipeline on 500 synthetic
submissions with planted copies.

## Layout

```text
services/hash-worker/
├── main.py              # entry point: --kafka (the service) or --zip (one-off run)
├── handler.py           # one JOB_CREATED event through the hash stage
├── kafka_client.py      # consumer/producer: retries, dead-letter topic, commits
├── minio_client.py      # streams source files (C/C++, Python) out of the ZIP, ZIP-bomb limits
├── pipeline.py          # the detection: submissions → filters → scores → flagged pairs
├── submissions.py       # grouping files into submissions, their documents and fingerprints
├── ast_engine.py        # tree-sitter tokenizer, C/C++ and Python (node types and their lines)
├── winnowing.py         # k-gram hashes and robust winnowing, with positions
├── comparator.py        # filters, exact scores of every pair, matching passages
├── state.py             # job state in Redis (status hash + pub/sub)
├── calibration/         # labelled benchmark classes (see its README)
├── scripts/             # calibrate.py, benchmark.py, fixture ZIPs for manual runs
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
