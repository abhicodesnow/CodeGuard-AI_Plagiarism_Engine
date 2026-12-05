"""MinIO client wrapper for streaming ZIP processing.

Provides a clean interface for:
- Streaming .cpp/.h/.cc/.cxx/.hpp/.c files from ZIP archives stored in MinIO,
  with limits that make ZIP bombs fail the job instead of the worker
- Uploading ZIP files and JSON result blobs
- Health-checking MinIO connectivity

Never imports from pipeline.py or algorithm modules — clean separation.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import struct
import tempfile
import zipfile
from dataclasses import dataclass, field
from typing import IO, Any, Iterator

from minio import Minio

logger = logging.getLogger(__name__)

# Extensions we process. Anything else is silently skipped.
CPP_EXTENSIONS = frozenset({".cpp", ".h", ".cc", ".cxx", ".hpp", ".c"})

# ZIPs up to this size are spooled in memory, larger ones go to a temp file.
_SPOOL_IN_MEMORY_BYTES = 16 * 1024 * 1024
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class ZipRejected(ValueError):
    """The ZIP can't be processed safely: not a ZIP, or over a limit (ZIP bomb).

    A ValueError, so the Kafka client sends the job to the DLQ without retrying.
    """


@dataclass(frozen=True)
class ZipLimits:
    """Caps on what a submission ZIP may make the worker do.

    Only C/C++ entries are ever decompressed, and each is bounded by
    ``max_file_bytes`` (Python's zipfile stops at an entry's declared size), so
    other entries can't expand at all: a bomb hidden in ``data.bin`` is inert
    and ignored. These limits bound the rest: the download, memory for the
    directory, and total decompressed source. A "source file" that is huge
    *and* compresses extremely well is a bomb, and fails the job outright.
    """

    max_zip_bytes: int = 1024 * 1024 * 1024          # compressed ZIP download
    max_entries: int = 50_000                         # entries in the central directory
    max_directory_bytes: int = 64 * 1024 * 1024       # size of the central directory
    max_source_bytes: int = 200 * 1024 * 1024         # C/C++ bytes decompressed in total
    max_ratio: float = 100.0                          # compression ratio of a C/C++ entry...
    ratio_min_bytes: int = 64 * 1024 * 1024           # ...that declares at least this size

    @classmethod
    def from_env(cls) -> ZipLimits:
        defaults = cls()
        return cls(
            max_zip_bytes=int(os.getenv("MAX_ZIP_BYTES", str(defaults.max_zip_bytes))),
            max_entries=int(os.getenv("MAX_ZIP_ENTRIES", str(defaults.max_entries))),
            max_directory_bytes=defaults.max_directory_bytes,
            max_source_bytes=int(os.getenv("MAX_ZIP_SOURCE_BYTES", str(defaults.max_source_bytes))),
            max_ratio=float(os.getenv("MAX_ZIP_RATIO", str(defaults.max_ratio))),
            ratio_min_bytes=defaults.ratio_min_bytes,
        )


@dataclass
class ZipEntry:
    """A single file entry extracted from a ZIP archive."""

    filename: str        # normalised path inside the ZIP e.g. "submissions/sol.cpp"
    source_code: str     # decoded content
    size_bytes: int
    encoding: str = "utf-8"   # "utf-8", "utf-16" or "cp1252" (fallback)


@dataclass
class ZipReport:
    """What stream_cpp_files skipped or decoded with a fallback (filled while iterating)."""

    skipped: list[str] = field(default_factory=list)            # "name: reason"
    fallback_decoded: list[str] = field(default_factory=list)   # decoded as Windows-1252


def normalise_member_path(name: str) -> str | None:
    """A ZIP member path made safe to use as a key, or None if nothing is left.

    Same rules as ``schemas.safe_member_path`` (backslashes → ``/``; empty,
    ``.`` and ``..`` segments dropped) plus control characters replaced, so
    the names the pipeline uses are already the object keys' names.
    """
    cleaned = _CONTROL_CHARS.sub("_", name.replace("\\", "/"))
    parts = [p for p in cleaned.split("/") if p not in ("", ".", "..")]
    return "/".join(parts) or None


def decode_source(raw: bytes) -> tuple[str, str]:
    """Decode a source file: UTF-8 (BOM allowed), UTF-16 with a BOM, else
    Windows-1252 — the usual encoding of student code written on Windows.
    Returns (text, encoding)."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def read_directory_size(fp: IO[bytes]) -> tuple[int, int]:
    """(entry count, central directory bytes) from the end-of-central-directory
    record, read before zipfile parses the directory into memory.

    Raises:
        ZipRejected: no end-of-central-directory record (not a ZIP).
    """
    fp.seek(0, os.SEEK_END)
    size = fp.tell()
    tail_len = min(size, 22 + 65_535)          # record + longest possible comment
    fp.seek(size - tail_len)
    tail = fp.read(tail_len)
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0 or len(tail) - pos < 22:
        raise ZipRejected("not a valid ZIP file")
    _, _, _, _, entries, dir_size, dir_offset, _ = struct.unpack("<4sHHHHIIH", tail[pos:pos + 22])
    if entries != 0xFFFF and dir_size != 0xFFFFFFFF and dir_offset != 0xFFFFFFFF:
        return entries, dir_size
    # ZIP64: the locator sits right before the record and points at the ZIP64 record
    loc = pos - 20
    if loc >= 0 and tail[loc:loc + 4] == b"PK\x06\x07":
        _, _, z64_offset, _ = struct.unpack("<4sIQI", tail[loc:loc + 20])
        fp.seek(z64_offset)
        record = fp.read(56)
        if len(record) == 56 and record[:4] == b"PK\x06\x06":
            fields = struct.unpack("<4sQHHIIQQQQ", record)
            return fields[7], fields[8]
    raise ZipRejected("not a valid ZIP file (unreadable ZIP64 directory)")


def _mib(n: float) -> str:
    return f"{n / (1024 * 1024):.0f} MB"


class MinIOClient:
    """Wrapper around the MinIO Python SDK for Codeguard operations."""

    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        secure: bool = False,
    ) -> None:
        self._client = Minio(
            endpoint,
            access_key=access_key,
            secret_key=secret_key,
            secure=secure,
        )

    def stream_cpp_files(
        self,
        bucket: str,
        object_key: str,
        max_file_bytes: int = 500_000,
        limits: ZipLimits | None = None,
        report: ZipReport | None = None,
    ) -> Iterator[ZipEntry]:
        """Stream a ZIP from MinIO, yielding only C/C++ source files.

        The ZIP is downloaded in chunks into a spooled temp file (memory up to
        16 MB, then disk), so a large upload never sits in RAM. Before any
        entry is read, the archive is checked against *limits*; a ZIP that
        fails a check raises :class:`ZipRejected` and yields nothing.

        Filters applied (each skip is recorded in *report*):
        - Only files matching CPP_EXTENSIONS (.cpp, .h, .cc, .cxx, .hpp, .c)
        - __MACOSX/ and ._ prefixed entries (macOS ZIP artifacts) are skipped
        - Files larger than *max_file_bytes* are skipped, never decompressed
        - Paths are normalised; a second entry with the same normalised path
          is skipped
        - Corrupt entries are skipped
        Files that are not UTF-8 are decoded as UTF-16 (with BOM) or
        Windows-1252 and listed in ``report.fallback_decoded``.

        Raises:
            ZipRejected: not a ZIP, or over a limit.
        """
        limits = limits or ZipLimits()
        report = report if report is not None else ZipReport()

        with tempfile.SpooledTemporaryFile(max_size=_SPOOL_IN_MEMORY_BYTES) as spool:
            self._download(bucket, object_key, spool, limits.max_zip_bytes)

            entries, dir_bytes = read_directory_size(spool)
            if entries > limits.max_entries:
                raise ZipRejected(
                    f"ZIP has {entries} entries (limit {limits.max_entries})",
                )
            if dir_bytes > limits.max_directory_bytes:
                raise ZipRejected(
                    f"ZIP directory is {_mib(dir_bytes)} (limit {_mib(limits.max_directory_bytes)})",
                )

            spool.seek(0)
            try:
                zf = zipfile.ZipFile(spool, "r")
            except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
                raise ZipRejected(f"not a valid ZIP file ({exc})") from exc

            with zf:
                selected = self._select_sources(zf, max_file_bytes, limits, report)
                for name, info in selected:
                    try:
                        with zf.open(info) as member:
                            raw = member.read(max_file_bytes + 1)
                    except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError) as exc:
                        report.skipped.append(f"{name}: unreadable entry ({exc})")
                        logger.warning("SKIP %s: unreadable entry (%s)", name, exc)
                        continue
                    if len(raw) > max_file_bytes:   # declared size lied
                        report.skipped.append(f"{name}: larger than {max_file_bytes} bytes")
                        continue

                    source_code, encoding = decode_source(raw)
                    if encoding == "cp1252":
                        report.fallback_decoded.append(name)
                        logger.warning("%s is not UTF-8 — decoded as Windows-1252", name)

                    yield ZipEntry(
                        filename=name,
                        source_code=source_code,
                        size_bytes=len(raw),
                        encoding=encoding,
                    )

    def _download(self, bucket: str, object_key: str, out: IO[bytes], max_bytes: int) -> None:
        """Copy an object into *out* chunk by chunk, refusing more than *max_bytes*."""
        response = self._client.get_object(bucket, object_key)
        try:
            received = 0
            while True:
                chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                received += len(chunk)
                if received > max_bytes:
                    raise ZipRejected(f"ZIP is larger than {_mib(max_bytes)}")
                out.write(chunk)
        finally:
            response.close()
            response.release_conn()

    @staticmethod
    def _select_sources(
        zf: zipfile.ZipFile,
        max_file_bytes: int,
        limits: ZipLimits,
        report: ZipReport,
    ) -> list[tuple[str, zipfile.ZipInfo]]:
        """Pick the C/C++ entries to read and check them against *limits* —
        using the sizes in the directory, before anything is decompressed."""
        selected: list[tuple[str, zipfile.ZipInfo]] = []
        seen: set[str] = set()
        source_bytes = 0
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename
            if raw_name.startswith("__MACOSX") or os.path.basename(raw_name).startswith("._"):
                continue
            if os.path.splitext(raw_name)[1].lower() not in CPP_EXTENSIONS:
                continue

            name = normalise_member_path(raw_name)
            if name is None:
                report.skipped.append(f"{raw_name!r}: unusable path")
                continue

            # A source file that expands this much is not source code.
            if (info.file_size >= limits.ratio_min_bytes
                    and info.file_size > limits.max_ratio * max(info.compress_size, 1)):
                ratio = info.file_size / max(info.compress_size, 1)
                raise ZipRejected(
                    f"possible ZIP bomb: {name} expands {ratio:.0f}x to "
                    f"{_mib(info.file_size)} (limit {limits.max_ratio:.0f}x)",
                )

            if info.file_size > max_file_bytes:
                report.skipped.append(f"{name}: larger than {max_file_bytes} bytes")
                logger.warning(
                    "SKIP %s: %d bytes exceeds limit %d", name, info.file_size, max_file_bytes,
                )
                continue
            if name in seen:
                report.skipped.append(f"{name}: duplicate path")
                continue
            seen.add(name)

            source_bytes += info.file_size
            if source_bytes > limits.max_source_bytes:
                raise ZipRejected(
                    f"C/C++ sources in the ZIP total more than {_mib(limits.max_source_bytes)}",
                )
            selected.append((name, info))
        return selected

    def upload_zip(
        self,
        bucket: str,
        object_key: str,
        data: io.BytesIO,
        length: int,
    ) -> str:
        """Upload a ZIP file to MinIO. Returns the object key."""
        data.seek(0)
        self._client.put_object(
            bucket_name=bucket,
            object_name=object_key,
            data=data,
            length=length,
            content_type="application/zip",
        )
        logger.info("Uploaded ZIP | key=%s | size=%d", object_key, length)
        return object_key

    def put_json(
        self,
        bucket: str,
        object_key: str,
        data: dict[str, Any],
    ) -> None:
        """Serialise *data* as JSON and upload to MinIO."""
        json_bytes = json.dumps(data, indent=2).encode("utf-8")
        self._client.put_object(
            bucket_name=bucket,
            object_name=object_key,
            data=io.BytesIO(json_bytes),
            length=len(json_bytes),
            content_type="application/json",
        )

    def ensure_bucket(self, bucket: str) -> None:
        """Create *bucket* if it does not exist (idempotent)."""
        if not self._client.bucket_exists(bucket):
            self._client.make_bucket(bucket)
            logger.info("Created MinIO bucket: %s", bucket)

    def put_text(
        self,
        bucket: str,
        object_key: str,
        text: str,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        """Upload a UTF-8 text object (used for extracted source files)."""
        raw = text.encode("utf-8")
        self._client.put_object(
            bucket_name=bucket,
            object_name=object_key,
            data=io.BytesIO(raw),
            length=len(raw),
            content_type=content_type,
        )

    def health_check(self) -> bool:
        """Return True if MinIO is reachable, False otherwise. Never raises."""
        try:
            self._client.list_buckets()
            return True
        except Exception:
            return False
