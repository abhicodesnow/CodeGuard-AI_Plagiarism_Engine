"""Submissions: the unit CodeGuard compares.

A submission is everything one student handed in. In a ZIP of a class's work:

* each top-level folder is one submission (``alice/main.cpp`` and
  ``alice/util.h`` both belong to ``alice``);
* each nested ZIP is one, named after it (``bob.zip`` → ``bob``; the ZIP
  reader gives its files the paths ``bob/...``);
* a file at the top level is a submission on its own.

Folders that every file shares (``assignment3/alice/...``,
``assignment3/bob/...``) are not submissions: that common prefix is stripped
first. Files of one submission are never compared with each other; their
fingerprints are merged and compared with other submissions'.

Each submission is shown, and its matches are reported, as one *document*:
its only file as it is, or all of its files one after another, each under a
``// ===== path =====`` header line.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from ast_engine import language_of, tokenize
from winnowing import fingerprint

logger = logging.getLogger(__name__)

# Token positions of a submission's files are spaced this far apart, so no
# match ever runs from the end of one file into the next.
_FILE_GAP = 1_000_000


def file_header(path: str) -> str:
    """The line that introduces a file in a multi-file submission's document."""
    return f"// ===== {path} ====="


def group_paths(paths: Iterable[str]) -> dict[str, dict[str, str]]:
    """Group file paths into submissions.

    Returns ``{submission name: {path in the job: path inside the submission}}``.
    Paths use ``/`` and are already normalised (no empty, ``.`` or ``..``
    segments), as the ZIP reader yields them.
    """
    split = {path: path.split("/") for path in paths}
    if not split:
        return {}

    # Longest run of leading folders shared by every file
    prefix: list[str] | None = None
    for parts in split.values():
        folders = parts[:-1]
        if prefix is None:
            prefix = folders
            continue
        common = 0
        while common < min(len(prefix), len(folders)) and prefix[common] == folders[common]:
            common += 1
        prefix = prefix[:common]
    strip = len(prefix or [])

    groups: dict[str, dict[str, str]] = {}
    for path, parts in sorted(split.items()):
        rest = parts[strip:]
        if len(rest) == 1:
            name, inner = rest[0], rest[0]
        else:
            name, inner = rest[0], "/".join(rest[1:])
        groups.setdefault(name, {})[path] = inner
    return groups


@dataclass
class Submission:
    """One submission's document and fingerprints.

    The fingerprint lists are parallel, in token order: fingerprint *i* has
    hash ``hashes[i]``, starts at token ``positions[i]`` and covers document
    lines ``start_lines[i]``–``end_lines[i]`` (1-based, inclusive).
    """

    name: str
    files: list[str]                     # paths inside the submission, sorted
    document: str
    token_count: int = 0
    hashes: list[int] = field(default_factory=list)
    positions: list[int] = field(default_factory=list)
    start_lines: list[int] = field(default_factory=list)
    end_lines: list[int] = field(default_factory=list)
    syntax_error_files: list[str] = field(default_factory=list)

    def fingerprint_set(self) -> set[int]:
        return set(self.hashes)

    @property
    def line_count(self) -> int:
        return self.document.count("\n")


def _text_of(source: str) -> str:
    return source if source.endswith("\n") or not source else source + "\n"


def build_submission(
    name: str,
    files: Mapping[str, str],
    *,
    k: int,
    w: int,
) -> Submission:
    """Tokenize and fingerprint one submission's files (``{inner path: source}``).

    Raises:
        UnicodeEncodeError: a source holds lone surrogates (see ast_engine.tokenize).
    """
    paths = sorted(files)
    multi = len(paths) > 1
    sub = Submission(name=name, files=paths, document="")
    parts: list[str] = []
    line = 0            # 0-based document line where the next file's text starts
    token_offset = 0

    for path in paths:
        source = files[path]
        if multi:
            parts.append(file_header(path) + "\n")
            line += 1
        text = _text_of(source)
        parts.append(text)

        stream = tokenize(source, language_of(path))
        if stream.had_errors:
            sub.syntax_error_files.append(path)
        for h, pos in fingerprint(stream.types, k, w):
            sub.hashes.append(h)
            sub.positions.append(token_offset + pos)
            sub.start_lines.append(line + stream.lines[pos] + 1)
            sub.end_lines.append(line + stream.lines[pos + k - 1] + 1)
        sub.token_count += len(stream)
        token_offset += len(stream) + _FILE_GAP
        line += text.count("\n")

        if multi:
            parts.append("\n")      # blank line before the next header
            line += 1

    sub.document = "".join(parts).rstrip("\n") + "\n" if parts else ""
    return sub


def fingerprint_files(files: Mapping[str, str], *, k: int, w: int) -> set[int]:
    """All fingerprint hashes of some files (used for the starter code)."""
    hashes: set[int] = set()
    for path, source in files.items():
        hashes.update(h for h, _ in fingerprint(tokenize(source, language_of(path)).types, k, w))
    return hashes
