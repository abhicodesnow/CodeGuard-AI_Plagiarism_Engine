"""The detection pipeline, from source files to flagged pairs.

    files → submissions (submissions.group_paths) → tokens → fingerprints
          → starter-code and common-code filters → exact pair scores
          → flagged pairs, with their matching passages

No I/O: the handler feeds it the files of a ZIP, scripts/calibrate.py the
files of the calibration corpus.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np

from comparator import (
    FilterStats,
    Match,
    PairScores,
    covered_lines,
    filter_fingerprints,
    find_matches,
    score_pairs,
)
from submissions import Submission, build_submission, fingerprint_files, group_paths

logger = logging.getLogger(__name__)

# Similarity threshold for jobs that don't set one. Chosen on the calibration
# corpus (calibration/README.md): no independent pair there reaches it, in its
# classes or in smaller ones cut from them.
DEFAULT_THRESHOLD = 0.40


@dataclass(frozen=True)
class DetectionParams:
    """How submissions are compared. The defaults come from the calibration
    benchmark (calibration/README.md); the threshold is set per job."""

    k: int = 12                       # tokens per k-gram
    w: int = 6                        # winnowing window (k-grams)
    common_fraction: float = 0.3      # see comparator.common_limit; 0 turns the filter off
    common_minimum: int = 5           # see comparator.common_limit
    min_shared: int = 10              # fewer shared fingerprints than this never flags a pair

    def __post_init__(self) -> None:
        if self.k < 1 or self.w < 1:
            raise ValueError(f"k and w must be at least 1 (got k={self.k}, w={self.w})")
        if not 0.0 <= self.common_fraction <= 1.0:
            raise ValueError(f"common_fraction must be in [0, 1], got {self.common_fraction}")
        if self.common_minimum < 2:
            raise ValueError(f"common_minimum must be at least 2, got {self.common_minimum}")
        if self.min_shared < 1:
            raise ValueError(f"min_shared must be at least 1, got {self.min_shared}")

    @property
    def max_gap(self) -> int:
        """Largest step, in tokens, between two fingerprints of one match."""
        return 3 * (self.k + self.w)


@dataclass
class Analysis:
    """Every submission of a job, compared with every other."""

    submissions: list[Submission]
    sets: list[set[int]]              # each submission's fingerprints after filtering
    scores: PairScores
    filters: FilterStats
    skipped: list[str]                # "path: reason"
    files_parsed: int
    params: DetectionParams
    elapsed_seconds: float = 0.0

    @property
    def total_pairs(self) -> int:
        n = len(self.submissions)
        return n * (n - 1) // 2


@dataclass
class FlaggedPair:
    a: Submission
    b: Submission
    similarity: float                 # 2|A∩B| / (|A|+|B|): what the threshold applies to
    containment: float                # |A∩B| / min(|A|, |B|)
    shared: int                       # fingerprints the two share (after filtering)
    size_a: int                       # fingerprints of each (after filtering)
    size_b: int
    matches: list[Match] = field(default_factory=list)

    @property
    def matched_lines_a(self) -> int:
        return covered_lines([(m.a_start, m.a_end) for m in self.matches])

    @property
    def matched_lines_b(self) -> int:
        return covered_lines([(m.b_start, m.b_end) for m in self.matches])


def build_submissions(
    files: Mapping[str, str],
    *,
    k: int,
    w: int,
    max_bytes: int = 500_000,
) -> tuple[list[Submission], list[str], int]:
    """Group files into submissions and fingerprint them.

    Returns ``(submissions, skipped, files parsed)``. A file is skipped (with
    the reason) if it is larger than *max_bytes* or not valid text; a
    submission none of whose files is usable is left out.
    """
    submissions: list[Submission] = []
    skipped: list[str] = []
    parsed = 0
    for name, members in group_paths(files).items():
        usable: dict[str, str] = {}
        for path, inner in members.items():
            try:
                size = len(files[path].encode("utf-8"))
            except UnicodeEncodeError:
                skipped.append(f"{path}: not valid text")
                continue
            if size > max_bytes:
                skipped.append(f"{path}: larger than {max_bytes} bytes")
                continue
            usable[inner] = files[path]
        if not usable:
            continue
        try:
            submissions.append(build_submission(name, usable, k=k, w=w))
        except Exception as exc:  # noqa: BLE001 — one bad submission must not sink the job
            logger.warning("SKIP submission %s: %s: %s", name, type(exc).__name__, exc)
            skipped.extend(f"{path}: could not be parsed ({exc})" for path in members)
            continue
        parsed += len(usable)
    return submissions, skipped, parsed


def compare_submissions(
    submissions: list[Submission],
    *,
    params: DetectionParams,
    base_files: Mapping[str, str] | None = None,
    skipped: list[str] | None = None,
    files_parsed: int = 0,
) -> Analysis:
    """Filter the submissions' fingerprints and score every pair of them.

    *base_files* is the starter code: its fingerprints are removed from
    every submission. *skipped* and *files_parsed* are carried into the result.
    """
    started = time.perf_counter()
    base = fingerprint_files(base_files, k=params.k, w=params.w) if base_files else None
    sets, stats = filter_fingerprints(
        [s.fingerprint_set() for s in submissions],
        base=base,
        common_fraction=params.common_fraction,
        common_minimum=params.common_minimum,
    )
    scores = score_pairs(sets)
    return Analysis(
        submissions=submissions,
        sets=sets,
        scores=scores,
        filters=stats,
        skipped=list(skipped or []),
        files_parsed=files_parsed,
        params=params,
        elapsed_seconds=time.perf_counter() - started,
    )


def analyze(
    files: Mapping[str, str],
    *,
    params: DetectionParams,
    base_files: Mapping[str, str] | None = None,
    max_bytes: int = 500_000,
) -> Analysis:
    """Group, fingerprint and score every pair of submissions in *files*."""
    started = time.perf_counter()
    submissions, skipped, parsed = build_submissions(
        files, k=params.k, w=params.w, max_bytes=max_bytes,
    )
    analysis = compare_submissions(
        submissions, params=params, base_files=base_files, skipped=skipped, files_parsed=parsed,
    )
    analysis.elapsed_seconds = time.perf_counter() - started
    return analysis


def flag_pairs(analysis: Analysis, threshold: float) -> list[FlaggedPair]:
    """Pairs whose similarity reaches *threshold* and that share at least
    ``params.min_shared`` fingerprints, most similar first, with their matches."""
    params = analysis.params
    scores = analysis.scores
    similarity, containment = scores.similarity, scores.containment
    keep = np.flatnonzero((similarity >= threshold) & (scores.shared >= params.min_shared))

    flagged: list[FlaggedPair] = []
    for p in keep:
        i, j = int(scores.a[p]), int(scores.b[p])
        sub_a, sub_b = analysis.submissions[i], analysis.submissions[j]
        shared = analysis.sets[i] & analysis.sets[j]
        flagged.append(FlaggedPair(
            a=sub_a,
            b=sub_b,
            similarity=float(similarity[p]),
            containment=float(containment[p]),
            shared=int(scores.shared[p]),
            size_a=len(analysis.sets[i]),
            size_b=len(analysis.sets[j]),
            matches=find_matches(sub_a, sub_b, shared, max_gap=params.max_gap),
        ))
    flagged.sort(key=lambda f: (-f.similarity, -f.shared, f.a.name, f.b.name))
    return flagged
