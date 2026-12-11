"""main.py --zip: the one-shot CLI pipeline against the real MinIO and Redis.

Runs the worker as a subprocess, the way a developer would from this directory,
on the sample classes in tests/cpp_samples.py.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import redis as redis_lib
from minio import Minio

from cpp_samples import ALICE, BOB_MAIN, BOB_STATS, CAROL, STARTER, STARTER_CLASS

pytestmark = pytest.mark.integration

SERVICE_DIR = Path(__file__).resolve().parents[2]


def _run_pipeline(
    infra, zip_path: str, job_id: str, timeout: int, base: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """python main.py --zip BUCKET/KEY --job-id ID [--base KEY], pointed at the test stack."""
    return subprocess.run(
        [sys.executable, "main.py", "--zip", zip_path, "--job-id", job_id,
         *(["--base", base] if base else [])],
        cwd=SERVICE_DIR,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={
            **os.environ,
            "MINIO_ENDPOINT": infra.minio_endpoint,
            "MINIO_ACCESS_KEY": infra.minio_access_key,
            "MINIO_SECRET_KEY": infra.minio_secret_key,
            "REDIS_URL": infra.redis_url,
        },
    )


def _make_zip(files: dict[str, str | bytes]) -> bytes:
    """Create an in-memory ZIP archive from filename → content mapping."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            zf.writestr(name, content)
    return buf.getvalue()


def _minio(infra) -> Minio:
    client = Minio(
        infra.minio_endpoint,
        access_key=infra.minio_access_key,
        secret_key=infra.minio_secret_key,
        secure=False,
    )
    if not client.bucket_exists(infra.submissions_bucket):
        client.make_bucket(infra.submissions_bucket)
    return client


def _put(client: Minio, bucket: str, key: str, data: bytes) -> None:
    client.put_object(bucket, key, io.BytesIO(data), len(data))


def _get(client: Minio, bucket: str, key: str) -> bytes:
    response = client.get_object(bucket, key)
    try:
        return response.read()
    finally:
        response.close()
        response.release_conn()


def _cleanup(client: Minio, infra, job_ids: list[str], keys: list[str]) -> None:
    r = redis_lib.from_url(infra.redis_url, decode_responses=True)
    for job_id in job_ids:
        for pair_id in r.lrange(f"job:{job_id}:pairs", 0, -1):
            r.delete(f"job:{job_id}:pair:{pair_id}")
        r.delete(f"job:{job_id}:status", f"job:{job_id}:pairs")
        keys = [*keys, f"results/{job_id}.json"]
        try:
            docs = list(client.list_objects(
                infra.reports_bucket, prefix=f"extracted/{job_id}/", recursive=True,
            ))
        except Exception:
            docs = []
        for doc in docs:
            client.remove_object(infra.reports_bucket, doc.object_name)
    for key in keys:
        try:
            client.remove_object(infra.submissions_bucket, key)
        except Exception:
            pass


class TestFullPipelineOnRealZip:
    """Upload a class's ZIP, run main.py --zip, check MinIO and Redis."""

    def test_submissions_are_compared_and_the_copy_is_flagged(self, infra) -> None:
        # alice: a folder of 2 files; bob: a ZIP inside the ZIP (he copied
        # alice); carol: a folder. The class sits in a folder of its own.
        upload = _make_zip({
            "hw3/alice/main.cpp": ALICE,
            "hw3/alice/main_old.cpp": ALICE,
            "hw3/bob.zip": _make_zip({"main.cpp": BOB_MAIN, "stats.h": BOB_STATS}),
            "hw3/carol/main.cpp": CAROL,
        })
        client = _minio(infra)
        bucket = infra.submissions_bucket
        object_key = "test-cli-pipeline.zip"
        job_id = "test-cli-pipeline-001"
        _put(client, bucket, object_key, upload)

        try:
            result = _run_pipeline(infra, f"{bucket}/{object_key}", job_id, timeout=60)
            assert result.returncode == 0, (
                f"Pipeline exited with code {result.returncode}\n"
                f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
            )

            summary = json.loads(_get(client, bucket, f"results/{job_id}.json"))
            assert summary["totalSubmissions"] == 3
            assert summary["totalFiles"] == 5
            assert [s["name"] for s in summary["submissions"]] == ["alice", "bob", "carol"]
            [pair] = summary["suspiciousPairs"]
            assert (pair["fileAName"], pair["fileBName"]) == ("alice", "bob")
            assert pair["schemaVersion"] == 2
            assert pair["similarityScore"] > 0.9
            assert pair["filesB"] == ["main.cpp", "stats.h"]
            assert pair["matches"]

            # The documents the ai-worker and the side-by-side view read
            alice = _get(client, infra.reports_bucket, f"extracted/{job_id}/alice").decode()
            assert alice.startswith("// ===== main.cpp =====\n#include <iostream>")
            assert "// ===== main_old.cpp =====" in alice

            r = redis_lib.from_url(infra.redis_url, decode_responses=True)
            status = r.hgetall(f"job:{job_id}:status")
            assert status["status"] == "COMPLETE"
            assert status["progress"] == "100"
            assert status["total_submissions"] == "3"
            assert status["total_files"] == "5"

            pair_ids = r.lrange(f"job:{job_id}:pairs", 0, -1)
            assert pair_ids == [pair["pairId"]]
            meta = r.hgetall(f"job:{job_id}:pair:{pair_ids[0]}")
            assert (meta["fileAName"], meta["fileBName"]) == ("alice", "bob")
            assert float(meta["containmentScore"]) > 0.9
            assert json.loads(meta["filesA"]) == ["main.cpp", "main_old.cpp"]
            assert int(meta["matchedLinesA"]) > 0
        finally:
            _cleanup(client, infra, [job_id], [object_key])

    def test_starter_code_given_with_base_is_removed(self, infra) -> None:
        client = _minio(infra)
        bucket = infra.submissions_bucket
        object_key, base_key = "test-cli-starter.zip", "test-cli-starter-base.cpp"
        _put(client, bucket, object_key, _make_zip(STARTER_CLASS))
        _put(client, bucket, base_key, STARTER.encode())
        jobs = ["test-cli-starter-001", "test-cli-starter-002"]

        try:
            # Without it, the starter code dave and erin both kept flags them
            plain = _run_pipeline(infra, f"{bucket}/{object_key}", jobs[0], timeout=60)
            assert plain.returncode == 0, plain.stderr
            summary = json.loads(_get(client, bucket, f"results/{jobs[0]}.json"))
            assert [(p["fileAName"], p["fileBName"]) for p in summary["suspiciousPairs"]] == [
                ("dave", "erin"),
            ]

            with_base = _run_pipeline(
                infra, f"{bucket}/{object_key}", jobs[1], timeout=60, base=base_key,
            )
            assert with_base.returncode == 0, with_base.stderr
            summary = json.loads(_get(client, bucket, f"results/{jobs[1]}.json"))
            assert summary["suspiciousPairs"] == []
            assert summary["starterCode"]["files"] == [base_key]
            assert summary["starterCode"]["fingerprints"] > 50

            status = redis_lib.from_url(infra.redis_url, decode_responses=True).hgetall(
                f"job:{jobs[1]}:status",
            )
            assert status["status"] == "COMPLETE"
            assert int(status["base_fingerprints"]) == summary["starterCode"]["fingerprints"]
        finally:
            _cleanup(client, infra, jobs, [object_key, base_key])


class TestPipelineFailsGracefullyOnMissingZip:
    """Pipeline must exit 1 and set FAILED status for a non-existent ZIP."""

    def test_pipeline_fails_gracefully_on_missing_zip(self, infra) -> None:
        job_id = "test-missing-zip-001"

        result = _run_pipeline(
            infra, f"{infra.submissions_bucket}/does-not-exist.zip", job_id, timeout=30,
        )

        assert result.returncode == 1, (
            f"Expected exit code 1, got {result.returncode}\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )

        # Verify Redis status is FAILED
        r = redis_lib.from_url(infra.redis_url, decode_responses=True)
        status_data = r.hgetall(f"job:{job_id}:status")
        assert status_data, "Redis status hash not found after failure"
        assert status_data["status"] == "FAILED"

        # Cleanup
        r.delete(f"job:{job_id}:status")
