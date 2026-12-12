"""MinIOClient.stream_source_files: which ZIP members become sources (C/C++ and Python).

The MinIO download is mocked with an in-memory ZIP (see test_zip_limits.py for
ZIP bombs and malformed archives).
"""

from __future__ import annotations

import io
import zipfile
from unittest.mock import MagicMock

from minio_client import MinIOClient


def _make_zip(files: dict[str, str | bytes]) -> bytes:
    """Create an in-memory ZIP archive from filename → content mapping."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            zf.writestr(name, content)
    return buf.getvalue()


def _mock_get_object(zip_bytes: bytes) -> MagicMock:
    """Create a mock MinIO get_object response streaming *zip_bytes* (read(n) chunks)."""
    response = MagicMock()
    response.read.side_effect = io.BytesIO(zip_bytes).read
    response.close = MagicMock()
    response.release_conn = MagicMock()
    return response


class TestZipEntrySkipsNonSource:
    """Only source files (C/C++ and Python) should be yielded from the ZIP."""

    def test_zip_entry_skips_non_source(self) -> None:
        zip_bytes = _make_zip({
            "readme.txt": "hello world",
            "notes.md": "# notes",
            "solution.cpp": "int main() { return 0; }",
        })

        client = MinIOClient.__new__(MinIOClient)
        client._client = MagicMock()
        client._client.get_object.return_value = _mock_get_object(zip_bytes)

        entries = list(client.stream_source_files("test-bucket", "test.zip"))

        assert len(entries) == 1
        assert entries[0].filename == "solution.cpp"
        assert "int main()" in entries[0].source_code


class TestZipEntrySkipsOversized:
    """Files exceeding max_file_bytes should be skipped silently."""

    def test_zip_entry_skips_oversized(self) -> None:
        large_content = "int x = 0;\n" * 100_000  # ~1.1MB
        zip_bytes = _make_zip({"huge.cpp": large_content})

        client = MinIOClient.__new__(MinIOClient)
        client._client = MagicMock()
        client._client.get_object.return_value = _mock_get_object(zip_bytes)

        entries = list(
            client.stream_source_files("test-bucket", "test.zip", max_file_bytes=1000),
        )
        assert len(entries) == 0


class TestZipEntryExtendsFileTypes:
    """All C/C++ extensions should be accepted: .cpp, .h, .cc, .cxx, .hpp, .c."""

    def test_accepts_all_cpp_extensions(self) -> None:
        zip_bytes = _make_zip({
            "main.cpp":    "int main() {}",
            "header.h":    "#pragma once",
            "impl.cc":     "void foo() {}",
            "source.cxx":  "void bar() {}",
            "template.hpp": "template<typename T> class X {};",
            "legacy.c":     "int old_func() { return 0; }",
            "readme.txt":  "should be excluded",
        })

        client = MinIOClient.__new__(MinIOClient)
        client._client = MagicMock()
        client._client.get_object.return_value = _mock_get_object(zip_bytes)

        entries = list(client.stream_source_files("test-bucket", "test.zip"))
        filenames = {e.filename for e in entries}

        assert filenames == {"main.cpp", "header.h", "impl.cc", "source.cxx", "template.hpp", "legacy.c"}

    def test_accepts_python(self) -> None:
        zip_bytes = _make_zip({"alice/solution.py": "print('hi')\n", "alice/notes.txt": "x"})

        client = MinIOClient.__new__(MinIOClient)
        client._client = MagicMock()
        client._client.get_object.return_value = _mock_get_object(zip_bytes)

        assert [e.filename for e in client.stream_source_files("test-bucket", "test.zip")] == [
            "alice/solution.py",
        ]


class TestZipEntrySkipsMacOSMetadata:
    """macOS __MACOSX/ and ._ prefixed entries should be skipped."""

    def test_skips_macos_metadata(self) -> None:
        zip_bytes = _make_zip({
            "main.cpp":             "int main() {}",
            "__MACOSX/main.cpp":    "mac metadata",
            "__MACOSX/._main.cpp":  "more mac metadata",
        })

        client = MinIOClient.__new__(MinIOClient)
        client._client = MagicMock()
        client._client.get_object.return_value = _mock_get_object(zip_bytes)

        entries = list(client.stream_source_files("test-bucket", "test.zip"))
        filenames = [e.filename for e in entries]

        assert filenames == ["main.cpp"]
