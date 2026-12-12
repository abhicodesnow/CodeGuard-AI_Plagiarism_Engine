#!/usr/bin/env python3
"""Smoke test of a running stack: upload a class, follow the job, check the results.

Runs against `docker compose up` on this machine (gateway on :4000, web on :3000)
and needs nothing but Python 3.11+. CI runs it after starting the whole stack:

    docker compose up -d --wait
    python3 scripts/smoke_test.py

The upload is the sample class of services/hash-worker/scripts/
create_integration_fixtures.py with its starter code: six students, one of
whom (bob) copied another (alice), renamed everything and split the code in
two. Two others share only the starter code. Exactly alice–bob must be flagged.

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
# The fixture's one copy: bob is alice's code renamed and split into two files
EXPECTED_PAIRS = [{"alice", "bob"}]
EXPECTED_SUBMISSIONS = 6            # alice, bob (a ZIP in the ZIP), carol, dave, erin, frank
EXPECTED_FILES = 8

UPLOAD_MUTATION = """
mutation Upload($input: UploadSubmissionsInput) {
  uploadSubmissions(input: $input) { jobId status }
}"""
STATUS_QUERY = "query($id: ID!) { jobStatus(jobId: $id) { status progress message } }"
RESULT_QUERY = """
query($id: ID!) {
  jobStatus(jobId: $id) {
    status progress suspiciousPairCount pairsAnalyzed
    totalSubmissions totalFiles baseCodeFingerprints commonFingerprints
  }
  suspiciousPairs(jobId: $id) {
    pairId fileAName fileBName similarityScore containmentScore sharedFingerprints
    filesA filesB linesA linesB matchedLinesA matchedLinesB
    verdict forensicReportKey needsReview isFallback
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


def upload(gateway: str, zip_path: Path, starter_path: Path | None = None) -> str:
    """POST the ZIP the way the web UI does: an "operations" field, a "file" field
    and, with starter code, a "baseCode" field. No threshold: the worker's default."""
    boundary = uuid.uuid4().hex
    operations = json.dumps({
        "query": UPLOAD_MUTATION,
        "variables": {"input": {"label": zip_path.name}},
    })

    def file_part(field: str, path: Path, content_type: str) -> bytes:
        return b"".join([
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
            f'filename="{path.name}"\r\nContent-Type: {content_type}\r\n\r\n'.encode(),
            path.read_bytes(), b"\r\n",
        ])

    body = b"".join([
        f'--{boundary}\r\nContent-Disposition: form-data; name="operations"\r\n\r\n'.encode(),
        operations.encode(), b"\r\n",
        file_part("file", zip_path, "application/zip"),
        file_part("baseCode", starter_path, "text/plain") if starter_path else b"",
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
        starter_path = Path(tmp) / "codeguard-starter.cpp"
        subprocess.run([sys.executable, str(FIXTURE_SCRIPT), "--out", str(zip_path),
                        "--starter-out", str(starter_path)],
                       check=True, capture_output=True)
        job_id = upload(args.gateway, zip_path, starter_path)
    print(f"uploaded {zip_path.name} with {starter_path.name} as job {job_id}")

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
    check(f"{EXPECTED_SUBMISSIONS} submissions of {EXPECTED_FILES} files (a ZIP in the ZIP is one)",
          (job["totalSubmissions"], job["totalFiles"]) == (EXPECTED_SUBMISSIONS, EXPECTED_FILES),
          f"{job['totalSubmissions']} submissions, {job['totalFiles']} files")
    check("the starter code was used", (job["baseCodeFingerprints"] or 0) > 0,
          f"{job['baseCodeFingerprints']} starter fingerprints, "
          f"{job['commonFingerprints']} common ones")
    check("exactly the copy is flagged (not the two students sharing starter code)",
          [{p["fileAName"], p["fileBName"]} for p in pairs] == EXPECTED_PAIRS,
          ", ".join(f"{p['fileAName']}↔{p['fileBName']} {p['similarityScore']:.2f}"
                    for p in pairs) or "no pairs")
    check("pairs carry containment, shared fingerprints and matched lines",
          bool(pairs) and all(
              0 < p["containmentScore"] <= 1 and p["sharedFingerprints"] > 0
              and 0 < p["matchedLinesA"] <= p["linesA"] and 0 < p["matchedLinesB"] <= p["linesB"]
              for p in pairs),
          ", ".join(f"containment {p['containmentScore']:.2f}, {p['sharedFingerprints']} shared, "
                    f"{p['matchedLinesA']}/{p['linesA']} and {p['matchedLinesB']}/{p['linesB']} "
                    f"lines" for p in pairs))
    check("pairs list each submission's files",
          bool(pairs) and all(p["filesA"] and p["filesB"] for p in pairs),
          "; ".join(f"{p['fileAName']}: {', '.join(p['filesA'])} / "
                    f"{p['fileBName']}: {', '.join(p['filesB'])}" for p in pairs))
    check("every pair has a verdict and a report",
          all(p["verdict"] and p["forensicReportKey"] == f"reports/{job_id}/{p['pairId']}.json"
              for p in pairs),
          ", ".join(sorted({p["verdict"] for p in pairs})))
    check("every pair says whether its verdict is the AI's own",
          bool(pairs) and all(isinstance(p["isFallback"], bool) for p in pairs),
          f"{sum(not p['isFallback'] for p in pairs)} AI verdicts, "
          f"{sum(bool(p['isFallback']) for p in pairs)} without")
    check("pairs without an AI verdict are flagged for review",
          all(p["needsReview"] for p in pairs if p["isFallback"]),
          f"{sum(bool(p['needsReview']) for p in pairs)}/{len(pairs)} need review")
    check("pairsAnalyzed == suspiciousPairCount == pairs",
          job["pairsAnalyzed"] == job["suspiciousPairCount"] == len(pairs),
          f"{job['pairsAnalyzed']}/{job['suspiciousPairCount']}/{len(pairs)}")

    # The web app serves the pages and the reports
    status, body = http(f"{args.web}/")
    check("web home page loads", status == 200 and b"Structural Plagiarism Engine" in body, status)
    status, _ = http(f"{args.web}/jobs/{job_id}")
    check("web job page loads", status == 200, status)
    reports = []
    for pair in pairs:
        status, body = http(f"{args.web}/api/reports/{job_id}/{pair['pairId']}")
        report = json.loads(body) if status == 200 else {}
        reports.append(report if report.get("pairId") == pair["pairId"] else None)
    check("every report loads through the web app", bool(pairs) and all(reports),
          f"{sum(map(bool, reports))}/{len(pairs)}")
    check("reports hold the matched passages and each submission's document",
          bool(pairs) and all(
              r and r.get("matches") and r.get("file_a_diff") and r.get("file_b_diff")
              for r in reports),
          "; ".join(f"{len(r.get('matches') or [])} passages" for r in reports if r))

    print(f"\n{'all checks passed' if not failures else f'{failures} check(s) failed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
