"""main.py --zip: the one-shot CLI pipeline against the real MinIO and Redis.

Runs the worker as a subprocess, the way a developer would from this directory.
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

pytestmark = pytest.mark.integration

SERVICE_DIR = Path(__file__).resolve().parents[2]


def _run_pipeline(infra, zip_path: str, job_id: str, timeout: int) -> subprocess.CompletedProcess[str]:
    """python main.py --zip BUCKET/KEY --job-id ID, pointed at the test stack."""
    return subprocess.run(
        [sys.executable, "main.py", "--zip", zip_path, "--job-id", job_id],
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


class TestFullPipelineOnRealZip:
    """End-to-end: create ZIP → upload → run pipeline → verify results."""

    def test_full_pipeline_on_real_zip(self, infra) -> None:
        # 3 plagiarism pairs (6 files total)
        cpp_files = {
            "pair1_orig.cpp": (
                "int solve(int n) {\n"
                "    int result = 0;\n"
                "    for (int i = 0; i < n; i++) {\n"
                "        result += i * i;\n"
                "        if (i % 2 == 0) { result -= i; }\n"
                "    }\n"
                "    int final_val = result + n;\n"
                "    for (int j = 0; j < n; j++) { final_val += j; }\n"
                "    return final_val;\n"
                "}\n"
            ),
            "pair1_clone.cpp": (
                "int solve(int count) {\n"
                "    int total = 0;\n"
                "    for (int idx = 0; idx < count; idx++) {\n"
                "        total += idx * idx;\n"
                "        if (idx % 2 == 0) { total -= idx; }\n"
                "    }\n"
                "    int answer = total + count;\n"
                "    for (int k = 0; k < count; k++) { answer += k; }\n"
                "    return answer;\n"
                "}\n"
            ),
            "pair2_orig.cpp": (
                "int sort_arr(int arr[], int size) {\n"
                "    for (int i = 0; i < size - 1; i++) {\n"
                "        for (int j = 0; j < size - i - 1; j++) {\n"
                "            if (arr[j] > arr[j + 1]) {\n"
                "                int temp = arr[j];\n"
                "                arr[j] = arr[j + 1];\n"
                "                arr[j + 1] = temp;\n"
                "            }\n"
                "        }\n"
                "    }\n"
                "    return 0;\n"
                "}\n"
            ),
            "pair2_clone.cpp": (
                "int sort_arr(int data[], int length) {\n"
                "    for (int x = 0; x < length - 1; x++) {\n"
                "        for (int y = 0; y < length - x - 1; y++) {\n"
                "            if (data[y] > data[y + 1]) {\n"
                "                int tmp = data[y];\n"
                "                data[y] = data[y + 1];\n"
                "                data[y + 1] = tmp;\n"
                "            }\n"
                "        }\n"
                "    }\n"
                "    return 0;\n"
                "}\n"
            ),
            "pair3_orig.cpp": (
                "int fibonacci(int n) {\n"
                "    if (n <= 0) return 0;\n"
                "    if (n == 1) return 1;\n"
                "    int a = 0, b = 1;\n"
                "    for (int i = 2; i <= n; i++) {\n"
                "        int c = a + b; a = b; b = c;\n"
                "    }\n"
                "    return b;\n"
                "}\n"
                "int factorial(int n) {\n"
                "    int result = 1;\n"
                "    for (int i = 2; i <= n; i++) { result *= i; }\n"
                "    return result;\n"
                "}\n"
            ),
            "pair3_clone.cpp": (
                "int fibonacci(int num) {\n"
                "    if (num <= 0) return 0;\n"
                "    if (num == 1) return 1;\n"
                "    int prev = 0, curr = 1;\n"
                "    for (int step = 2; step <= num; step++) {\n"
                "        int next = prev + curr; prev = curr; curr = next;\n"
                "    }\n"
                "    return curr;\n"
                "}\n"
                "int factorial(int val) {\n"
                "    int product = 1;\n"
                "    for (int k = 2; k <= val; k++) { product *= k; }\n"
                "    return product;\n"
                "}\n"
            ),
        }

        # Create and upload ZIP
        zip_bytes = _make_zip(cpp_files)
        minio_client = Minio(
            infra.minio_endpoint,
            access_key=infra.minio_access_key,
            secret_key=infra.minio_secret_key,
            secure=False,
        )
        bucket = infra.submissions_bucket
        if not minio_client.bucket_exists(bucket):
            minio_client.make_bucket(bucket)

        object_key = "test-cli-pipeline.zip"
        minio_client.put_object(
            bucket_name=bucket,
            object_name=object_key,
            data=io.BytesIO(zip_bytes),
            length=len(zip_bytes),
            content_type="application/zip",
        )

        job_id = "test-cli-pipeline-001"

        try:
            # Run the pipeline as a subprocess
            result = _run_pipeline(infra, f"{bucket}/{object_key}", job_id, timeout=60)

            assert result.returncode == 0, (
                f"Pipeline exited with code {result.returncode}\n"
                f"STDOUT:\n{result.stdout}\n"
                f"STDERR:\n{result.stderr}"
            )

            # Verify result JSON in MinIO
            response = minio_client.get_object(bucket, f"results/{job_id}.json")
            try:
                result_data = json.loads(response.read().decode("utf-8"))
            finally:
                response.close()
                response.release_conn()

            assert result_data["totalFiles"] == 6, (
                f"Expected 6 total files, got {result_data['totalFiles']}"
            )
            assert len(result_data["suspiciousPairs"]) >= 3, (
                f"Expected >= 3 suspicious pairs, got {len(result_data['suspiciousPairs'])}"
            )
            for pair in result_data["suspiciousPairs"]:
                assert pair["similarityScore"] >= 0.5, (
                    f"Pair {pair['pairId']} similarity {pair['similarityScore']} < 0.5"
                )
                # Verify SuspiciousPairEvent schema fields
                assert "schemaVersion" in pair
                assert "eventType" in pair
                assert pair["eventType"] == "SUSPICIOUS_PAIR"
                assert pair["fileAObjectKey"].startswith("extracted/")

            # Verify Redis status
            r = redis_lib.from_url(infra.redis_url, decode_responses=True)
            status_data = r.hgetall(f"job:{job_id}:status")
            assert status_data, "Redis status hash not found"
            assert status_data["status"] == "COMPLETE"
            assert status_data["progress"] == "100"

            # Verify job pairs stored
            pairs = r.lrange(f"job:{job_id}:pairs", 0, -1)
            assert len(pairs) >= 3, f"Expected >= 3 pair IDs, got {len(pairs)}"

        finally:
            # Cleanup
            try:
                minio_client.remove_object(bucket, object_key)
            except Exception:
                pass
            try:
                minio_client.remove_object(bucket, f"results/{job_id}.json")
            except Exception:
                pass
            try:
                r = redis_lib.from_url(infra.redis_url, decode_responses=True)
                r.delete(f"job:{job_id}:status")
                r.delete(f"job:{job_id}:pairs")
            except Exception:
                pass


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
