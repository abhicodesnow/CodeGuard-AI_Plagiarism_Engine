"""Build the sample class upload: a ZIP of six students' work, and the starter code.

Usage:
    # Write the ZIP and the starter code, to upload them in the web UI
    # (no dependencies needed)
    python scripts/create_integration_fixtures.py --out codeguard-fixture.zip \
        --starter-out codeguard-starter.cpp

    # Upload both to MinIO for the CLI path (main.py --zip); needs `minio`
    python scripts/create_integration_fixtures.py

The upload needs MinIO at localhost:9000 (docker compose up).

What is in it (the sources are tests/cpp_samples.py):

    class/alice/main.cpp, class/alice/main_old.cpp   alice: two copies of her code
    class/bob.zip  → main.cpp, stats.h                bob copied alice, renamed
                                                      everything and split it in two
    class/carol/main.cpp                              carol worked alone
    class/dave/table.cpp, class/erin/table.cpp        both kept the starter code and
                                                      wrote the rest themselves
    class/frank/table.cpp                             frank threw the starter code away

With the starter code uploaded, alice–bob is the one suspicious pair. Without
it, dave–erin is flagged too: all they share is the starter code.
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from cpp_samples import CLASS, STARTER, STARTER_CLASS  # noqa: E402

ZIP_KEY = "test-integration.zip"
STARTER_KEY = "test-integration-base.cpp"
EXPECTED_PAIRS = [("alice", "bob")]                     # with the starter code
EXPECTED_PAIRS_WITHOUT_STARTER = [("alice", "bob"), ("dave", "erin")]


def _zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def build_zip() -> bytes:
    """The class as an in-memory ZIP, bob's work as a ZIP inside it."""
    bob = {path.split("/", 1)[1]: source for path, source in CLASS.items()
           if path.startswith("bob/")}
    files: dict[str, str | bytes] = {
        f"class/{path}": source for path, source in {**CLASS, **STARTER_CLASS}.items()
        if not path.startswith("bob/")
    }
    files["class/bob.zip"] = _zip(bob)
    return _zip(files)


def build_starter() -> bytes:
    return STARTER.encode("utf-8")


def create_and_upload() -> None:
    """Upload the ZIP and the starter code to MinIO."""
    from minio import Minio

    endpoint = os.getenv("MINIO_ENDPOINT", "localhost:9000")
    access_key = os.getenv("MINIO_ACCESS_KEY", "codeguard")
    secret_key = os.getenv("MINIO_SECRET_KEY", "codeguard-secret-change-in-prod")

    client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=False)

    bucket = os.getenv("MINIO_BUCKET_SUBMISSIONS", "codeguard-submissions")
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)

    for key, data, kind in (
        (ZIP_KEY, build_zip(), "application/zip"),
        (STARTER_KEY, build_starter(), "text/x-c++src"),
    ):
        client.put_object(bucket, key, io.BytesIO(data), len(data), content_type=kind)
        print(f"✓ Uploaded {bucket}/{key} ({len(data):,} bytes)")
    print(f"  Run: python main.py --zip {bucket}/{ZIP_KEY} --job-id test-001 --base {STARTER_KEY}")
    print(f"  Expected: {', '.join(f'{a}–{b}' for a, b in EXPECTED_PAIRS)} flagged "
          "(without --base also dave–erin)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", help="write the ZIP to this path instead of uploading it")
    parser.add_argument("--starter-out", help="write the starter code to this path")
    args = parser.parse_args(argv)
    if args.out or args.starter_out:
        if args.out:
            Path(args.out).write_bytes(build_zip())
            print(f"✓ Wrote {args.out}")
        if args.starter_out:
            Path(args.starter_out).write_bytes(build_starter())
            print(f"✓ Wrote {args.starter_out}")
    else:
        create_and_upload()


if __name__ == "__main__":
    main()
