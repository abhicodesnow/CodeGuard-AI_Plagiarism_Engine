"""ZIP handling limits: ZIP bombs fail the job, odd archives don't crash it.

Unit tests — the MinIO download is mocked with an in-memory stream.
"""

from __future__ import annotations

import io
import zipfile
from unittest.mock import MagicMock

import pytest

from minio_client import (
    MinIOClient,
    ZipLimits,
    ZipRejected,
    ZipReport,
    decode_source,
    normalise_member_path,
)

SOURCE = "int main() { int x = 0; for (int i = 0; i < 10; i++) x += i; return x; }\n"


def _zip(files: dict[str, bytes | str], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, content in files.items():
            zf.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return buf.getvalue()


def _client(zip_bytes: bytes) -> MinIOClient:
    response = MagicMock()
    response.read.side_effect = io.BytesIO(zip_bytes).read
    client = MinIOClient.__new__(MinIOClient)
    client._client = MagicMock()
    client._client.get_object.return_value = response
    return client


def _read(zip_bytes: bytes, limits: ZipLimits | None = None, max_file_bytes: int = 500_000):
    report = ZipReport()
    entries = list(_client(zip_bytes).stream_source_files(
        "bucket", "key.zip", max_file_bytes=max_file_bytes, limits=limits, report=report,
    ))
    return entries, report


class TestZipBombs:
    def test_highly_compressed_source_file_is_rejected(self) -> None:
        # 4 MB of zeros named like a source file compresses ~1000x
        bomb = _zip({"solution.cpp": b"\0" * (4 * 1024 * 1024), "ok.cpp": SOURCE})
        limits = ZipLimits(ratio_min_bytes=1024 * 1024)
        with pytest.raises(ZipRejected, match="possible ZIP bomb: solution.cpp expands"):
            _read(bomb, limits)

    def test_bomb_hidden_in_a_non_source_file_is_ignored(self) -> None:
        # Never decompressed, so it can't hurt: the job goes on with the sources
        zip_bytes = _zip({"data.bin": b"\0" * (4 * 1024 * 1024), "a.cpp": SOURCE, "b.cpp": SOURCE})
        entries, _ = _read(zip_bytes, ZipLimits(ratio_min_bytes=1024 * 1024))
        assert sorted(e.filename for e in entries) == ["a.cpp", "b.cpp"]

    def test_too_many_entries_is_rejected_before_parsing(self) -> None:
        zip_bytes = _zip({f"f{i}.txt": "x" for i in range(10)})
        with pytest.raises(ZipRejected, match="10 entries"):
            _read(zip_bytes, ZipLimits(max_entries=5))

    def test_total_source_size_is_capped(self) -> None:
        zip_bytes = _zip({f"s{i}.cpp": SOURCE * 20 for i in range(10)})
        with pytest.raises(ZipRejected, match="sources in the ZIP total more than"):
            _read(zip_bytes, ZipLimits(max_source_bytes=5_000))

    def test_download_size_is_capped(self) -> None:
        zip_bytes = _zip({"a.cpp": SOURCE})
        with pytest.raises(ZipRejected, match="larger than"):
            _read(zip_bytes, ZipLimits(max_zip_bytes=len(zip_bytes) - 1))

    def test_not_a_zip_is_rejected(self) -> None:
        with pytest.raises(ZipRejected, match="not a valid ZIP"):
            _read(b"this is a text file, not a zip" * 10)

    def test_oversized_source_is_skipped_not_decompressed(self) -> None:
        zip_bytes = _zip({"big.cpp": SOURCE * 1000, "a.cpp": SOURCE})
        entries, report = _read(zip_bytes, max_file_bytes=10_000)
        assert [e.filename for e in entries] == ["a.cpp"]
        assert report.skipped == ["big.cpp: larger than 10000 bytes"]


class TestEntryPaths:
    def test_paths_are_normalised(self) -> None:
        zip_bytes = _zip({"../../etc/a.cpp": SOURCE, "dir\\b.cpp": SOURCE, "./c.cpp": SOURCE})
        entries, _ = _read(zip_bytes)
        assert sorted(e.filename for e in entries) == ["c.cpp", "dir/b.cpp", "etc/a.cpp"]

    def test_second_entry_with_the_same_normalised_path_is_skipped(self) -> None:
        # Both would be stored as extracted/{job}/x/a.cpp: keep only the first
        zip_bytes = _zip({"x/a.cpp": SOURCE, "x\\a.cpp": SOURCE.replace("10", "20")})
        entries, report = _read(zip_bytes)
        assert [e.filename for e in entries] == ["x/a.cpp"]
        assert "10" in entries[0].source_code
        assert report.skipped == ["x/a.cpp: duplicate path"]

    def test_normalise_member_path(self) -> None:
        assert normalise_member_path("a\\..\\b/./c.cpp") == "a/b/c.cpp"
        assert normalise_member_path("bad\x01name.cpp") == "bad_name.cpp"
        assert normalise_member_path("../..") is None


class TestDecoding:
    def test_windows_1252_file_is_read_and_reported(self) -> None:
        latin = "// Résumé – naïve\n" + SOURCE
        zip_bytes = _zip({"a.cpp": latin.encode("cp1252"), "b.cpp": SOURCE})
        entries, report = _read(zip_bytes)
        by_name = {e.filename: e for e in entries}
        assert by_name["a.cpp"].source_code == latin
        assert by_name["a.cpp"].encoding == "cp1252"
        assert report.fallback_decoded == ["a.cpp"]

    def test_decode_source(self) -> None:
        assert decode_source("é".encode("utf-8")) == ("é", "utf-8")
        assert decode_source(b"\xef\xbb\xbfint x;") == ("int x;", "utf-8")       # BOM dropped
        assert decode_source("int y;".encode("utf-16")) == ("int y;", "utf-16")
        assert decode_source(b"\x93quoted\x94") == ("“quoted”", "cp1252")
