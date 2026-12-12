"""ZIPs inside the uploaded ZIP (one per student, usually) and single uploaded files.

Unit tests: the ZIPs are built in memory (test_zip_limits.py covers the limits
on the uploaded ZIP itself).
"""

from __future__ import annotations

import io
import os
import zipfile
from unittest.mock import MagicMock

import pytest

from minio_client import (
    MinIOClient,
    ZipEntry,
    ZipLimits,
    ZipRejected,
    ZipReport,
    read_zip_sources,
)
from submissions import group_paths

SOURCE = "int main() { int x = 0; for (int i = 0; i < 10; i++) x += i; return x; }\n"
HEADER = "#pragma once\nint helper(int v);\n"


def _zip(
    files: dict[str, bytes | str], compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, content in files.items():
            zf.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return buf.getvalue()


def _read(
    zip_bytes: bytes, limits: ZipLimits | None = None, max_file_bytes: int = 500_000,
) -> tuple[list[ZipEntry], ZipReport]:
    report = ZipReport()
    entries = list(read_zip_sources(
        io.BytesIO(zip_bytes), max_file_bytes=max_file_bytes, limits=limits, report=report,
    ))
    return entries, report


def _names(entries: list[ZipEntry]) -> list[str]:
    return sorted(e.filename for e in entries)


def _mark_encrypted(zip_bytes: bytes, name: str) -> bytes:
    """Set the "encrypted" flag of an entry (zipfile can't write encrypted ZIPs)."""
    data = bytearray(zip_bytes)
    encoded = name.encode()
    for signature, flags_at, name_len_at, name_at in (
        (b"PK\x03\x04", 6, 26, 30),        # local file header
        (b"PK\x01\x02", 8, 28, 46),        # central directory header
    ):
        pos = data.find(signature)
        while pos >= 0:
            length = int.from_bytes(data[pos + name_len_at:pos + name_len_at + 2], "little")
            if data[pos + name_at:pos + name_at + length] == encoded:
                data[pos + flags_at] |= 0x01
            pos = data.find(signature, pos + 4)
    return bytes(data)


class TestZipsInTheZip:
    def test_each_inner_zip_becomes_a_folder(self) -> None:
        upload = _zip({
            "alice.zip": _zip({"main.cpp": SOURCE, "util.h": HEADER}),
            "bob/main.cpp": SOURCE,
            "carol.zip": _zip({"src/main.cpp": SOURCE}),
        })
        entries, report = _read(upload)
        assert _names(entries) == [
            "alice/main.cpp", "alice/util.h", "bob/main.cpp", "carol/src/main.cpp",
        ]
        assert report.skipped == []
        assert set(group_paths(e.filename for e in entries)) == {"alice", "bob", "carol"}

    def test_an_inner_zip_in_a_folder_keeps_the_folder(self) -> None:
        upload = _zip({"hw3/alice.zip": _zip({"main.cpp": SOURCE}), "hw3/bob.cpp": SOURCE})
        entries, _ = _read(upload)
        assert _names(entries) == ["hw3/alice/main.cpp", "hw3/bob.cpp"]
        assert set(group_paths(e.filename for e in entries)) == {"alice", "bob.cpp"}

    def test_only_one_level_is_opened(self) -> None:
        inner = _zip({"main.cpp": SOURCE, "old.zip": _zip({"main.cpp": SOURCE})})
        entries, report = _read(_zip({"alice.zip": inner, "bob.cpp": SOURCE}))
        assert _names(entries) == ["alice/main.cpp", "bob.cpp"]
        assert report.skipped == ["alice/old.zip: a ZIP in a ZIP in the ZIP, not opened"]

    def test_a_file_named_zip_that_is_not_one_is_skipped(self) -> None:
        entries, report = _read(_zip({"alice.zip": "not a zip at all", "bob.cpp": SOURCE}))
        assert _names(entries) == ["bob.cpp"]
        assert report.skipped == ["alice.zip: not a readable ZIP"]

    def test_windows_paths(self) -> None:
        upload = _zip({"hw3\\alice.zip": _zip({"src\\main.cpp": SOURCE}), "hw3\\bob.cpp": SOURCE})
        entries, _ = _read(upload)
        assert _names(entries) == ["hw3/alice/src/main.cpp", "hw3/bob.cpp"]

    def test_files_already_in_the_zip_win_over_an_inner_zips(self) -> None:
        upload = _zip({
            "alice.zip": _zip({"main.cpp": SOURCE.replace("10", "20")}),
            "alice/main.cpp": SOURCE,
        })
        entries, report = _read(upload)
        assert _names(entries) == ["alice/main.cpp"]
        assert "10" in entries[0].source_code
        assert report.skipped == ["alice/main.cpp: duplicate path"]

    def test_macos_artifacts_are_skipped_inside_and_out(self) -> None:
        upload = _zip({
            "alice.zip": _zip({"main.cpp": SOURCE, "__MACOSX/._main.cpp": "junk", "._x.cpp": "junk"}),
            "__MACOSX/._alice.zip": "junk",
            "bob.cpp": SOURCE,
        })
        entries, report = _read(upload)
        assert _names(entries) == ["alice/main.cpp", "bob.cpp"]
        assert report.skipped == []

    def test_encrypted_entries_are_skipped(self) -> None:
        inner = _mark_encrypted(_zip({"secret.cpp": SOURCE, "main.cpp": SOURCE}), "secret.cpp")
        upload = _mark_encrypted(
            _zip({"locked.cpp": SOURCE, "alice.zip": inner, "bob.cpp": SOURCE}), "locked.cpp",
        )
        entries, report = _read(upload)
        assert _names(entries) == ["alice/main.cpp", "bob.cpp"]
        assert [s.split(":")[0] for s in report.skipped] == ["locked.cpp", "alice/secret.cpp"]
        assert all("unreadable entry" in s for s in report.skipped)


class TestLimitsCountInnerZips:
    def test_a_large_inner_zip_is_skipped(self) -> None:
        # Random bytes: the inner ZIP is big and doesn't compress
        big = _zip({"data.bin": os.urandom(1_500_000), "main.cpp": SOURCE}, zipfile.ZIP_STORED)
        limits = ZipLimits(max_nested_zip_bytes=1024 * 1024)
        entries, report = _read(_zip({"alice.zip": big, "bob.cpp": SOURCE}), limits)
        assert _names(entries) == ["bob.cpp"]
        assert report.skipped == ["alice.zip: larger than 1 MB, not opened"]

    def test_an_inner_zip_that_compresses_like_a_bomb_rejects_the_upload(self) -> None:
        # ZIPs hardly compress; one that shrinks 1000x is not a real ZIP of code
        inner = _zip({"data.bin": b"\0" * (2 * 1024 * 1024)}, zipfile.ZIP_STORED)
        with pytest.raises(ZipRejected, match="possible ZIP bomb: alice.zip expands"):
            _read(_zip({"alice.zip": inner, "bob.cpp": SOURCE}))

    def test_entries_of_inner_zips_count(self) -> None:
        inner = _zip({f"f{i}.txt": "x" for i in range(5)})
        upload = _zip({"alice.zip": inner, "bob.cpp": SOURCE, "carol.cpp": SOURCE})
        with pytest.raises(ZipRejected, match=r"8 entries, counting the ZIPs in it \(limit 6\)"):
            _read(upload, ZipLimits(max_entries=6))

    def test_sources_of_inner_zips_count(self) -> None:
        inner = _zip({f"s{i}.cpp": SOURCE * 10 for i in range(5)})
        upload = _zip({"alice.zip": inner, "bob.cpp": SOURCE})
        with pytest.raises(ZipRejected, match="sources in the ZIP total more than"):
            _read(upload, ZipLimits(max_source_bytes=2_000))

    def test_inner_zips_together_are_capped(self) -> None:
        inner = _zip({"main.cpp": SOURCE * 20})
        upload = _zip({f"s{i}.zip": inner for i in range(4)})
        with pytest.raises(ZipRejected, match="ZIPs in the ZIP total more than"):
            _read(upload, ZipLimits(max_zip_bytes=3 * len(inner)))


def _client(data: bytes) -> MinIOClient:
    response = MagicMock()
    response.read.side_effect = io.BytesIO(data).read
    client = MinIOClient.__new__(MinIOClient)
    client._client = MagicMock()
    client._client.get_object.return_value = response
    return client


class TestMinIOClient:
    def test_stream_source_files_opens_inner_zips(self) -> None:
        upload = _zip({"alice.zip": _zip({"main.cpp": SOURCE}), "bob.cpp": SOURCE})
        entries = list(_client(upload).stream_source_files("bucket", "job.zip"))
        assert _names(entries) == ["alice/main.cpp", "bob.cpp"]

    def test_read_source_reads_one_file(self) -> None:
        entry = _client(SOURCE.encode()).read_source("bucket", "submissions/job-base.cpp")
        assert entry.filename == "job-base.cpp"
        assert entry.source_code == SOURCE
        assert entry.encoding == "utf-8"

    def test_read_source_decodes_like_the_zip_reader(self) -> None:
        latin = "// Résumé\n" + SOURCE
        entry = _client(latin.encode("cp1252")).read_source("bucket", "base.cpp")
        assert entry.source_code == latin
        assert entry.encoding == "cp1252"

    def test_read_source_refuses_a_large_file(self) -> None:
        with pytest.raises(ZipRejected, match="file is larger than 100 bytes"):
            _client(SOURCE.encode() * 5).read_source("bucket", "base.cpp", max_file_bytes=100)
