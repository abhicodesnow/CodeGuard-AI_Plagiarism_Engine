"""MinIO client wrapper for streaming ZIP processing.

Provides a clean interface for:
- Streaming source files (C/C++ and Python, SOURCE_EXTENSIONS) from ZIP archives stored in MinIO,
  and from the ZIPs inside them (one level), with limits that make ZIP bombs
  fail the job instead of the worker
- Reading a single uploaded source file
- Uploading ZIP files, JSON result blobs and extracted sources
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

from ast_engine import LANGUAGE_OF_EXTENSION

logger = logging.getLogger(__name__)

# Extensions we process (C/C++ and Python, see ast_engine). Anything else is skipped.
SOURCE_EXTENSIONS = frozenset(LANGUAGE_OF_EXTENSION)
ZIP_EXTENSION = ".zip"

# A ZIP inside the ZIP that declares at least this size must not expand more
# than ZipLimits.max_ratio: ZIPs hardly compress, so one that does is a bomb.
_NESTED_RATIO_MIN_BYTES = 1024 * 1024

# Reading an entry can fail in more ways than a corrupt ZIP: unsupported
# compression (NotImplementedError), encryption (RuntimeError), truncation.
_ENTRY_ERRORS = (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError)

# ZIPs up to this size are spooled in memory, larger ones go to a temp file.
_SPOOL_IN_MEMORY_BYTES = 16 * 1024 * 1024
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class ZipRejected(ValueError):
    """The ZIP can't be processed safely: not a ZIP, or over a limit (ZIP bomb).

    A ValueError, so the Kafka client sends the job to the DLQ without retrying.
    """


class NotAZip(ZipRejected):
    """The bytes are not a readable ZIP. Fails the job for the uploaded ZIP;
    a ZIP inside it that is not readable is only skipped."""


@dataclass(frozen=True)
class ZipLimits:
    """Caps on what a submission ZIP may make the worker do.

    Only C/C++ entries and ZIPs inside the ZIP are ever decompressed, each
    bounded by its declared size (Python's zipfile stops there), so other
    entries can't expand at all: a bomb hidden in ``data.bin`` is inert and
    ignored. These limits bound the rest: the download, memory for the
    directories, the ZIPs inside the ZIP, and total decompressed source. A
    "source file" that is huge *and* compresses extremely well is a bomb, and
    fails the job outright; so is a ZIP inside the ZIP that compresses well.

    The entry and source limits count the ZIPs inside the ZIP too.
    """

    max_zip_bytes: int = 1024 * 1024 * 1024          # compressed ZIP download; also the
                                                      # ZIPs inside it, decompressed, in total
    max_entries: int = 50_000                         # entries in the central directories
    max_directory_bytes: int = 64 * 1024 * 1024       # size of one central directory
    max_source_bytes: int = 200 * 1024 * 1024         # C/C++ bytes decompressed in total
    max_ratio: float = 100.0                          # compression ratio of a C/C++ entry...
    ratio_min_bytes: int = 64 * 1024 * 1024           # ...that declares at least this size
    max_nested_zip_bytes: int = 64 * 1024 * 1024      # a larger ZIP inside the ZIP is skipped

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
            max_nested_zip_bytes=int(os.getenv(
                "MAX_NESTED_ZIP_BYTES", str(defaults.max_nested_zip_bytes),
            )),
        )


@dataclass
class ZipEntry:
    """A single file entry extracted from a ZIP archive."""

    filename: str        # normalised path inside the ZIP e.g. "submissions/sol.cpp";
                         # in a ZIP inside it, under the inner ZIP's name: "alice.zip"'s
                         # "main.cpp" is "alice/main.cpp"
    source_code: str     # decoded content
    size_bytes: int
    encoding: str = "utf-8"   # "utf-8", "utf-16" or "cp1252" (fallback)


@dataclass
class ZipReport:
    """What stream_source_files skipped or decoded with a fallback (filled while iterating)."""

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
        raise NotAZip("not a valid ZIP file")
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
    raise NotAZip("not a valid ZIP file (unreadable ZIP64 directory)")


def _mib(n: float) -> str:
    return f"{n / (1024 * 1024):.0f} MB"


@dataclass
class _Budget:
    """What one upload has used of its limits so far, across the ZIPs in it."""

    limits: ZipLimits
    entries: int = 0
    source_bytes: int = 0
    nested_bytes: int = 0
    seen: set[str] = field(default_factory=set)


def read_zip_sources(
    fp: IO[bytes],
    *,
    max_file_bytes: int = 500_000,
    limits: ZipLimits | None = None,
    report: ZipReport | None = None,
) -> Iterator[ZipEntry]:
    """Yield the C/C++ source files of the ZIP in *fp*, and of the ZIPs in it.

    Before any entry is read, the archive is checked against *limits*; a ZIP
    that fails a check raises :class:`ZipRejected` and yields nothing. A ZIP
    inside it (one level deep: a ZIP in that one is skipped) is checked the same
    way when its turn comes, and its files are named under its own name without
    ``.zip``: each one is usually a student's submission.

    Filters applied (each skip is recorded in *report*):
    - Only files matching SOURCE_EXTENSIONS (.c .cc .cpp .cxx .h .hpp .py)
    - __MACOSX/ and ._ prefixed entries (macOS ZIP artifacts) are skipped
    - Files larger than *max_file_bytes* are skipped, never decompressed, and so
      are ZIPs inside the ZIP larger than ``limits.max_nested_zip_bytes``
    - Paths are normalised; a second entry with the same normalised path
      is skipped
    - Corrupt or encrypted entries, and ZIPs inside the ZIP that are not
      readable ZIPs, are skipped
    Files that are not UTF-8 are decoded as UTF-16 (with BOM) or
    Windows-1252 and listed in ``report.fallback_decoded``.

    Raises:
        ZipRejected: not a ZIP, or over a limit.
    """
    limits = limits or ZipLimits()
    report = report if report is not None else ZipReport()
    budget = _Budget(limits)

    with _open_zip(fp, budget, "ZIP") as zf:
        sources, nested = _select_entries(zf, max_file_bytes, budget, report, prefix="")
        yield from _read_sources(zf, sources, max_file_bytes, report)

        for folder, info in nested:
            label = f"{folder}.zip"
            with tempfile.SpooledTemporaryFile(max_size=_SPOOL_IN_MEMORY_BYTES) as inner_fp:
                try:
                    with zf.open(info) as member:
                        _copy_bounded(member, inner_fp, limits.max_nested_zip_bytes)
                    inner = _open_zip(inner_fp, budget, label)
                except NotAZip:
                    report.skipped.append(f"{label}: not a readable ZIP")
                    continue
                except _ENTRY_ERRORS as exc:
                    report.skipped.append(f"{label}: unreadable entry ({exc})")
                    logger.warning("SKIP %s: unreadable entry (%s)", label, exc)
                    continue
                with inner:
                    inner_sources, _ = _select_entries(
                        inner, max_file_bytes, budget, report, prefix=f"{folder}/",
                    )
                    yield from _read_sources(inner, inner_sources, max_file_bytes, report)


def _open_zip(fp: IO[bytes], budget: _Budget, label: str) -> zipfile.ZipFile:
    """Check a ZIP's directory against the limits, then open it."""
    limits = budget.limits
    entries, dir_bytes = read_directory_size(fp)
    budget.entries += entries
    if budget.entries > limits.max_entries:
        counting = "" if budget.entries == entries else ", counting the ZIPs in it"
        raise ZipRejected(f"ZIP has {budget.entries} entries{counting} (limit {limits.max_entries})")
    if dir_bytes > limits.max_directory_bytes:
        raise ZipRejected(
            f"{label} directory is {_mib(dir_bytes)} (limit {_mib(limits.max_directory_bytes)})",
        )
    fp.seek(0)
    try:
        return zipfile.ZipFile(fp, "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise NotAZip(f"not a valid ZIP file ({exc})") from exc


def _copy_bounded(src: IO[bytes], out: IO[bytes], max_bytes: int) -> None:
    copied = 0
    while chunk := src.read(_DOWNLOAD_CHUNK_BYTES):
        copied += len(chunk)
        if copied > max_bytes:          # declared size lied
            raise zipfile.BadZipFile(f"larger than its declared size, over {_mib(max_bytes)}")
        out.write(chunk)


def _is_macos_artifact(raw_name: str) -> bool:
    return raw_name.startswith("__MACOSX") or os.path.basename(raw_name).startswith("._")


def _select_entries(
    zf: zipfile.ZipFile,
    max_file_bytes: int,
    budget: _Budget,
    report: ZipReport,
    *,
    prefix: str,
) -> tuple[list[tuple[str, zipfile.ZipInfo]], list[tuple[str, zipfile.ZipInfo]]]:
    """Pick the C/C++ entries to read, and the ZIPs inside to open (only when
    *prefix* is empty: one level deep), checking them against the limits using
    the sizes in the directory, before anything is decompressed.

    Returns ``(sources, nested)``: (path, entry) of each source file, and
    (folder its files go in, entry) of each ZIP inside.
    """
    limits = budget.limits
    sources: list[tuple[str, zipfile.ZipInfo]] = []
    nested: list[tuple[str, zipfile.ZipInfo]] = []
    for info in zf.infolist():
        if info.is_dir() or _is_macos_artifact(info.filename):
            continue
        raw_name = info.filename
        suffix = os.path.splitext(raw_name)[1].lower()
        if suffix not in SOURCE_EXTENSIONS and suffix != ZIP_EXTENSION:
            continue

        name = normalise_member_path(raw_name)
        # The folder an inner ZIP's files go in: its path without ".zip"
        folder = name and normalise_member_path(name[:-len(ZIP_EXTENSION)])
        if name is None or (suffix == ZIP_EXTENSION and folder is None):
            report.skipped.append(f"{prefix}{raw_name!r}: unusable path")
            continue
        name = prefix + name

        if suffix == ZIP_EXTENSION:
            if prefix:
                report.skipped.append(f"{name}: a ZIP in a ZIP in the ZIP, not opened")
                continue
            if (info.file_size >= _NESTED_RATIO_MIN_BYTES
                    and info.file_size > limits.max_ratio * max(info.compress_size, 1)):
                ratio = info.file_size / max(info.compress_size, 1)
                raise ZipRejected(
                    f"possible ZIP bomb: {name} expands {ratio:.0f}x to {_mib(info.file_size)}",
                )
            if info.file_size > limits.max_nested_zip_bytes:
                report.skipped.append(
                    f"{name}: larger than {_mib(limits.max_nested_zip_bytes)}, not opened",
                )
                continue
            budget.nested_bytes += info.file_size
            if budget.nested_bytes > limits.max_zip_bytes:
                raise ZipRejected(
                    f"ZIPs in the ZIP total more than {_mib(limits.max_zip_bytes)}",
                )
            nested.append((folder, info))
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
        if name in budget.seen:
            report.skipped.append(f"{name}: duplicate path")
            continue
        budget.seen.add(name)

        budget.source_bytes += info.file_size
        if budget.source_bytes > limits.max_source_bytes:
            raise ZipRejected(
                f"C/C++ sources in the ZIP total more than {_mib(limits.max_source_bytes)}",
            )
        sources.append((name, info))
    return sources, nested


def _read_sources(
    zf: zipfile.ZipFile,
    selected: list[tuple[str, zipfile.ZipInfo]],
    max_file_bytes: int,
    report: ZipReport,
) -> Iterator[ZipEntry]:
    for name, info in selected:
        try:
            with zf.open(info) as member:
                raw = member.read(max_file_bytes + 1)
        except _ENTRY_ERRORS as exc:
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

    def stream_source_files(
        self,
        bucket: str,
        object_key: str,
        max_file_bytes: int = 500_000,
        limits: ZipLimits | None = None,
        report: ZipReport | None = None,
    ) -> Iterator[ZipEntry]:
        """Stream a ZIP from MinIO, yielding its C/C++ source files.

        The ZIP is downloaded in chunks into a spooled temp file (memory up to
        16 MB, then disk), so a large upload never sits in RAM; then
        :func:`read_zip_sources` reads it.

        Raises:
            ZipRejected: not a ZIP, or over a limit.
        """
        limits = limits or ZipLimits()
        with tempfile.SpooledTemporaryFile(max_size=_SPOOL_IN_MEMORY_BYTES) as spool:
            self._download(bucket, object_key, spool, limits.max_zip_bytes)
            yield from read_zip_sources(
                spool, max_file_bytes=max_file_bytes, limits=limits, report=report,
            )

    def read_source(self, bucket: str, object_key: str, max_file_bytes: int = 500_000) -> ZipEntry:
        """A single uploaded source file (not a ZIP), decoded like a ZIP's.

        Raises:
            ZipRejected: larger than *max_file_bytes*.
        """
        buf = io.BytesIO()
        self._download(bucket, object_key, buf, max_file_bytes, what="file")
        raw = buf.getvalue()
        source_code, encoding = decode_source(raw)
        name = normalise_member_path(object_key.rsplit("/", 1)[-1]) or "source"
        return ZipEntry(filename=name, source_code=source_code, size_bytes=len(raw), encoding=encoding)

    def _download(
        self, bucket: str, object_key: str, out: IO[bytes], max_bytes: int, what: str = "ZIP",
    ) -> None:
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
                    limit = _mib(max_bytes) if max_bytes >= 1024 * 1024 else f"{max_bytes} bytes"
                    raise ZipRejected(f"{what} is larger than {limit}")
                out.write(chunk)
        finally:
            response.close()
            response.release_conn()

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
