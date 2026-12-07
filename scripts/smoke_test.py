#!/usr/bin/env python3
"""Smoke test of a running stack: upload a ZIP, follow the job, check the results.

Runs against `docker compose up` on this machine (gateway on :4000, web on :3000)
and needs nothing but Python 3.11+. CI runs it after starting the whole stack:

    docker compose up -d --wait
    python3 scripts/smoke_test.py

Without an LLM key the ai-worker stores INCONCLUSIVE fallback reports. That is
enough here: the test checks that every pair gets a verdict and a report, not
what the verdict says.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURE_SCRIPT = REPO / "services" / "hash-worker" / "scripts" / "create_integration_fixtures.py"
THRESHOLD = 0.7  # what the web UI sends
# The fixture's canonical clone: student_bob.cpp is student_alice.cpp with renamed variables
EXPECTED_PAIR = {"student_alice.cpp", "student_bob.cpp"}

UPLOAD_MUTATION = """
mutation Upload($input: UploadSubmissionsInput) {
  uploadSubmissions(input: $input) { jobId status }
}"""
STATUS_QUERY = "query($id: ID!) { jobStatus(jobId: $id) { status progress message } }"
RESULT_QUERY = """
query($id: ID!) {
  jobStatus(jobId: $id) { status progress suspiciousPairCount pairsAnalyzed }
  suspiciousPairs(jobId: $id) {
    pairId fileAName fileBName similarityScore verdict forensicReportKey
  }
}"""


def http(url: str, data: bytes | None = None, headers: dict[str, str] | None = None,
         timeout: float = 30) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def graphql(gateway: str, query: str, variables: dict[str, object]) -> dict:
    status, body = http(
        f"{gateway}/graphql",
        json.dumps({"query": query, "variables": variables}).encode(),
        {"Content-Type": "application/json"},
    )
    result = json.loads(body)
    if status != 200 or result.get("errors"):
        raise RuntimeError(f"GraphQL request failed ({status}): {result.get('errors')}")
    return result["data"]


def upload(gateway: str, zip_path: Path) -> str:
    """POST the ZIP the way the web UI does: an "operations" field and a "file" field."""
    boundary = uuid.uuid4().hex
    operations = json.dumps({
        "query": UPLOAD_MUTATION,
        "variables": {"input": {"similarityThreshold": THRESHOLD, "label": zip_path.name}},
    })
    body = b"".join([
        f'--{boundary}\r\nContent-Disposition: form-data; name="operations"\r\n\r\n'.encode(),
        operations.encode(), b"\r\n",
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{zip_path.name}"\r\nContent-Type: application/zip\r\n\r\n'.encode(),
        zip_path.read_bytes(), b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    status, raw = http(
        f"{gateway}/graphql", body,
        {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=120,
    )
    result = json.loads(raw)
    if status != 200 or result.get("errors"):
        raise RuntimeError(f"upload failed ({status}): {result.get('errors')}")
    return result["data"]["uploadSubmissions"]["jobId"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gateway", default="http://localhost:4000")
    parser.add_argument("--web", default="http://localhost:3000")
    parser.add_argument("--timeout", type=float, default=300, help="seconds to wait for COMPLETE")
    args = parser.parse_args()

    failures = 0

    def check(name: str, ok: bool, detail: object = "") -> None:
        nonlocal failures
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail != "" else ""))

    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / "codeguard-fixture.zip"
        subprocess.run([sys.executable, str(FIXTURE_SCRIPT), "--out", str(zip_path)],
                       check=True, capture_output=True)
        job_id = upload(args.gateway, zip_path)
    print(f"uploaded {zip_path.name} as job {job_id}")

    # Follow the job to a terminal state
    started, job, timeline = time.monotonic(), {}, []
    while time.monotonic() - started < args.timeout:
        job = graphql(args.gateway, STATUS_QUERY, {"id": job_id})["jobStatus"] or {}
        if not timeline or timeline[-1] != job.get("status"):
            timeline.append(job.get("status"))
        if job.get("status") in ("COMPLETE", "FAILED"):
            break
        time.sleep(1)
    elapsed = time.monotonic() - started
    check("job reaches COMPLETE", job.get("status") == "COMPLETE",
          f"{' → '.join(map(str, timeline))} in {elapsed:.0f}s; {job.get('message')}")
    if job.get("status") != "COMPLETE":
        return 1

    data = graphql(args.gateway, RESULT_QUERY, {"id": job_id})
    job, pairs = data["jobStatus"], data["suspiciousPairs"]
    check("progress is 100", job["progress"] == 100, job["progress"])
    check("the renamed-variable clone is flagged",
          any({p["fileAName"], p["fileBName"]} == EXPECTED_PAIR for p in pairs),
          ", ".join(f"{p['fileAName']}↔{p['fileBName']}" for p in pairs))
    check(f"every pair scores ≥ {THRESHOLD}",
          bool(pairs) and all(p["similarityScore"] >= THRESHOLD for p in pairs),
          ", ".join(f"{p['similarityScore']:.2f}" for p in pairs))
    check("every pair has a verdict and a report",
          all(p["verdict"] and p["forensicReportKey"] == f"reports/{job_id}/{p['pairId']}.json"
              for p in pairs),
          ", ".join(sorted({p["verdict"] for p in pairs})))
    check("pairsAnalyzed == suspiciousPairCount == pairs",
          job["pairsAnalyzed"] == job["suspiciousPairCount"] == len(pairs),
          f"{job['pairsAnalyzed']}/{job['suspiciousPairCount']}/{len(pairs)}")

    # The web app serves the pages and the reports
    status, body = http(f"{args.web}/")
    check("web home page loads", status == 200 and b"Structural Plagiarism Engine" in body, status)
    status, _ = http(f"{args.web}/jobs/{job_id}")
    check("web job page loads", status == 200, status)
    report_ok = []
    for pair in pairs:
        status, body = http(f"{args.web}/api/reports/{job_id}/{pair['pairId']}")
        report_ok.append(status == 200 and json.loads(body).get("pairId") == pair["pairId"])
    check("every report loads through the web app", bool(pairs) and all(report_ok),
          f"{sum(report_ok)}/{len(pairs)}")

    print(f"\n{'all checks passed' if not failures else f'{failures} check(s) failed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
