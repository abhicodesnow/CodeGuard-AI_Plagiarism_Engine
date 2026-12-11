"""Create edge case ZIP files and upload them to MinIO.

Usage:
    python scripts/create_edge_case_zip.py --case single_file
    python scripts/create_edge_case_zip.py --case all_broken
    python scripts/create_edge_case_zip.py --case no_cpp_files
    python scripts/create_edge_case_zip.py --case cheating_ring
    python scripts/create_edge_case_zip.py --case zips_in_the_zip

Each case prints what the job should end with. Requires: docker compose up
(MinIO at localhost:9000).
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zipfile
from pathlib import Path

from minio import Minio

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from cpp_samples import ALICE, BOB_MAIN, BOB_STATS, CAROL, DAVE_OWN, ERIN_OWN, FRANK  # noqa: E402

_ALICE_NAMES = r"\b(sum_of_squares|count_above|average|values|total|count|limit|sum|data|x|v)\b"


def _renamed(source: str, suffix: str) -> str:
    """*source* with its identifiers renamed: the same tokens, different text."""
    return re.sub(_ALICE_NAMES, lambda m: f"{m[0]}_{suffix}", source)


def _zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


CASES: dict[str, tuple[dict[str, str | bytes], str]] = {
    "single_file": (
        {"only_one.cpp": ALICE},
        "FAILED: need at least 2 submissions to compare",
    ),
    "all_broken": (
        {
            "broken_a.cpp": "int bad_function( { int x = ; return x }",
            "broken_b.cpp": "class Incomplete { void method( }",
            "broken_c.cpp": "#include <iostream> int main { cout << ; }",
        },
        "COMPLETE with no suspicious pairs (the files with syntax errors are listed "
        "in the results)",
    ),
    "no_cpp_files": (
        {"readme.txt": "No C++ here", "notes.pdf": "binary data"},
        "FAILED: no C/C++ source files",
    ),
    "cheating_ring": (
        # Four students hand in one program with the names changed, four work
        # alone. A ring bigger than the common-code limit (5 submissions here,
        # 30% of a large class) would look like boilerplate: see
        # calibration/README.md.
        {
            **{f"ring{i}/main.cpp": _renamed(ALICE, f"r{i}") for i in range(1, 5)},
            "carol/main.cpp": CAROL,
            "frank/table.cpp": FRANK,
            "gina/table.cpp": DAVE_OWN,
            "hugo/table.cpp": ERIN_OWN,
        },
        "COMPLETE or AI_ANALYSIS with the 6 pairs of ring1..ring4 flagged, nothing else",
    ),
    "zips_in_the_zip": (
        # Every student handed in a ZIP; bob's is a copy of alice's
        {
            "alice.zip": _zip({"main.cpp": ALICE}),
            "bob.zip": _zip({"main.cpp": BOB_MAIN, "stats.h": BOB_STATS}),
            "carol.zip": _zip({"main.cpp": CAROL}),
        },
        "COMPLETE or AI_ANALYSIS with alice–bob flagged, nothing else",
    ),
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Create edge case test ZIPs")
    parser.add_argument("--case", choices=list(CASES.keys()), required=True)
    args = parser.parse_args()

    endpoint = os.getenv("MINIO_ENDPOINT", "localhost:9000")
    access_key = os.getenv("MINIO_ACCESS_KEY", "codeguard")
    secret_key = os.getenv("MINIO_SECRET_KEY", "codeguard-secret-change-in-prod")

    client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=False)

    bucket = os.getenv("MINIO_BUCKET_SUBMISSIONS", "codeguard-submissions")
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)

    files, expected = CASES[args.case]
    data = _zip(files)
    object_key = f"edge-{args.case}.zip"
    client.put_object(
        bucket_name=bucket,
        object_name=object_key,
        data=io.BytesIO(data),
        length=len(data),
        content_type="application/zip",
    )

    print(f"✓ Uploaded edge case ZIP: {object_key}")
    print(f"  Files: {len(files)}")
    print(f"  Run: python main.py --zip {bucket}/{object_key} --job-id edge-{args.case}")
    print(f"  Expected: {expected}")


if __name__ == "__main__":
    main()
