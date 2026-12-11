"""Compare submissions by their fingerprints.

1. **Filter.** Fingerprints of the starter code are removed from every
   submission, and so is any fingerprint more submissions share than
   :func:`common_limit` allows: code everyone has (boilerplate, the parts of
   the assignment there's one way to write) says nothing about who copied.
2. **Score.** For every pair of submissions that still share a fingerprint,
   exactly — no sampling — the fingerprints they share and:

   * *similarity*, ``2|A∩B| / (|A| + |B|)``: the share of the two
     submissions' fingerprints they have in common (the Dice coefficient,
     what JPlag and Dolos call average similarity). Pairs are flagged on it.
   * *containment*, ``|A∩B| / min(|A|, |B|)``: how much of the smaller
     submission is in the other. It stays high when a copy was padded with
     extra code or only part of a submission was copied.
3. **Locate.** For a flagged pair, the shared fingerprints are chained into
   matching passages: line ranges of one submission and the lines of the
   other they match.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy import sparse

from submissions import Submission


def similarity(fp_a: set[int], fp_b: set[int]) -> float:
    """``2|A∩B| / (|A| + |B|)``; 0.0 when both sets are empty."""
    total = len(fp_a) + len(fp_b)
    if total == 0:
        return 0.0
    return 2 * len(fp_a & fp_b) / total


def jaccard(fp_a: set[int], fp_b: set[int]) -> float:
    """``|A∩B| / |A∪B|``; 0.0 when both sets are empty."""
    if not fp_a and not fp_b:
        return 0.0
    shared = len(fp_a & fp_b)
    return shared / (len(fp_a) + len(fp_b) - shared)


def containment(fp_a: set[int], fp_b: set[int]) -> float:
    """``|A∩B| / min(|A|, |B|)``; 0.0 when either set is empty."""
    smaller = min(len(fp_a), len(fp_b))
    if smaller == 0:
        return 0.0
    return len(fp_a & fp_b) / smaller


# ── Filtering ─────────────────────────────────────────────────────────────────


def common_limit(n_submissions: int, fraction: float, minimum: int) -> int | None:
    """Most submissions a fingerprint may appear in and still count.

    ``max(⌊fraction × n⌋, min(minimum, n − 1))``: *fraction* of a large class,
    *minimum* submissions in a small one, and always fewer than all *n*, so
    code every submission has never counts. ``None`` (no limit) when
    *fraction* is 0, or with fewer than 3 submissions, where nothing tells
    common code from copied code.

    Code only two students share is the best evidence there is that one copied
    from the other, and code up to *minimum* students share always counts, so
    a ring of a few students who copied from each other stays visible. (Moss's
    ``-m`` option is the same idea; its manual suggests 3 or 4 for small
    assignments with many similar solutions.)
    """
    if fraction <= 0 or n_submissions < 3:
        return None
    return max(math.floor(fraction * n_submissions), min(minimum, n_submissions - 1))


@dataclass
class FilterStats:
    base_fingerprints: int | None      # distinct starter-code fingerprints (None: no starter code)
    common_limit: int | None           # see common_limit()
    common_fingerprints: int           # distinct fingerprints dropped as common


def filter_fingerprints(
    sets: Sequence[set[int]],
    *,
    base: set[int] | None = None,
    common_fraction: float = 0.0,
    common_minimum: int = 0,
) -> tuple[list[set[int]], FilterStats]:
    """Drop starter-code and common fingerprints from each submission's set."""
    if base:
        sets = [s - base for s in sets]
    else:
        sets = [set(s) for s in sets]

    limit = common_limit(len(sets), common_fraction, common_minimum)
    common: set[int] = set()
    if limit is not None:
        counts: dict[int, int] = {}
        for s in sets:
            for h in s:
                counts[h] = counts.get(h, 0) + 1
        common = {h for h, c in counts.items() if c > limit}
        if common:
            sets = [s - common for s in sets]

    stats = FilterStats(
        base_fingerprints=None if base is None else len(base),
        common_limit=limit,
        common_fingerprints=len(common),
    )
    return sets, stats


# ── Scoring ───────────────────────────────────────────────────────────────────


@dataclass
class PairScores:
    """Every pair of submissions that shares at least one fingerprint.

    Parallel arrays: pair *p* is submissions ``a[p]`` and ``b[p]`` (``a < b``),
    sharing ``shared[p]`` fingerprints. Pairs that share nothing score 0 and
    are left out.
    """

    a: np.ndarray
    b: np.ndarray
    shared: np.ndarray
    sizes: np.ndarray                 # fingerprints per submission (after filtering)

    @property
    def similarity(self) -> np.ndarray:
        total = self.sizes[self.a] + self.sizes[self.b]
        return 2 * self.shared / np.maximum(total, 1)

    @property
    def jaccard(self) -> np.ndarray:
        union = self.sizes[self.a] + self.sizes[self.b] - self.shared
        return self.shared / np.maximum(union, 1)

    @property
    def containment(self) -> np.ndarray:
        smaller = np.minimum(self.sizes[self.a], self.sizes[self.b])
        return self.shared / np.maximum(smaller, 1)

    def __len__(self) -> int:
        return len(self.a)


def score_pairs(sets: Sequence[set[int]]) -> PairScores:
    """Exact fingerprint overlap of every pair of submissions.

    The sets become the rows of a sparse 0/1 matrix *M* (submissions ×
    fingerprints); ``M·Mᵀ`` counts the fingerprints each pair shares. The
    work grows with the pairs that actually share fingerprints, not with all
    n² pairs, and common fingerprints, which would make every pair share
    something, are filtered out before this.
    """
    n = len(sets)
    sizes = np.fromiter((len(s) for s in sets), dtype=np.int64, count=n)
    vocab: dict[int, int] = {}
    cols: list[int] = []
    for s in sets:
        for h in s:
            cols.append(vocab.setdefault(h, len(vocab)))
    empty = np.zeros(0, dtype=np.int64)
    if not cols or n < 2:
        return PairScores(a=empty, b=empty, shared=empty, sizes=sizes)

    rows = np.repeat(np.arange(n, dtype=np.int64), sizes)
    data = np.ones(len(cols), dtype=np.int32)
    m = sparse.csr_matrix((data, (rows, np.asarray(cols, dtype=np.int64))), shape=(n, len(vocab)))
    overlap = sparse.triu(m @ m.T, k=1).tocoo()
    order = np.lexsort((overlap.col, overlap.row))
    return PairScores(
        a=overlap.row[order].astype(np.int64),
        b=overlap.col[order].astype(np.int64),
        shared=overlap.data[order].astype(np.int64),
        sizes=sizes,
    )


# ── Matching passages ─────────────────────────────────────────────────────────


@dataclass
class Match:
    """Lines of submission A's document that match lines of B's (1-based, inclusive)."""

    a_start: int
    a_end: int
    b_start: int
    b_end: int
    fingerprints: int                 # shared fingerprints chained into this match

    def as_event(self) -> dict[str, int]:
        return {"startA": self.a_start, "endA": self.a_end,
                "startB": self.b_start, "endB": self.b_end}


def find_matches(
    sub_a: Submission,
    sub_b: Submission,
    shared: set[int],
    *,
    max_gap: int,
    min_fingerprints: int = 2,
    max_occurrences: int = 8,
) -> list[Match]:
    """Chain the fingerprints two submissions share into matching passages.

    Each place a shared fingerprint occurs in A, paired with each place it
    occurs in B, is an anchor. Anchors are chained when both sides move
    forward by at most *max_gap* tokens (copied code that was edited here and
    there breaks a few k-grams, not the chain); each chain of at least
    *min_fingerprints* anchors is a match. A fingerprint that repeats more than
    *max_occurrences* times in one submission is left out of the chaining
    (it still counts in the scores).
    """
    occ_a = _occurrences(sub_a, shared, max_occurrences)
    occ_b = _occurrences(sub_b, shared, max_occurrences)
    anchors = sorted(
        (ia, ib)
        for h, places_a in occ_a.items()
        for ia in places_a
        for ib in occ_b.get(h, ())
    )

    chains: list[list[tuple[int, int]]] = []
    open_chains: list[list[tuple[int, int]]] = []
    pos_a, pos_b = sub_a.positions, sub_b.positions
    for ia, ib in anchors:
        pa, pb = pos_a[ia], pos_b[ib]
        open_chains = [c for c in open_chains if pa - pos_a[c[-1][0]] <= max_gap]
        best: list[tuple[int, int]] | None = None
        best_gap = 0
        for chain in open_chains:
            la, lb = chain[-1]
            da, db = pa - pos_a[la], pb - pos_b[lb]
            if 0 < da <= max_gap and 0 < db <= max_gap and (best is None or da + db < best_gap):
                best, best_gap = chain, da + db
        if best is None:
            best = []
            chains.append(best)
            open_chains.append(best)
        best.append((ia, ib))

    matches = [
        Match(
            a_start=min(sub_a.start_lines[ia] for ia, _ in chain),
            a_end=max(sub_a.end_lines[ia] for ia, _ in chain),
            b_start=min(sub_b.start_lines[ib] for _, ib in chain),
            b_end=max(sub_b.end_lines[ib] for _, ib in chain),
            fingerprints=len(chain),
        )
        for chain in chains
        if len(chain) >= min_fingerprints
    ]
    return _merge_overlapping(matches)


def _occurrences(sub: Submission, shared: set[int], cap: int) -> dict[int, list[int]]:
    places: dict[int, list[int]] = {}
    for i, h in enumerate(sub.hashes):
        if h in shared:
            places.setdefault(h, []).append(i)
    return {h: p for h, p in places.items() if len(p) <= cap}


def _merge_overlapping(matches: list[Match]) -> list[Match]:
    """Merge matches whose line ranges overlap or touch on both sides."""
    merged: list[Match] = []
    for m in sorted(matches, key=lambda m: (m.a_start, m.b_start)):
        for prev in reversed(merged[-4:]):
            if (m.a_start <= prev.a_end + 1 and prev.a_start <= m.a_end + 1
                    and m.b_start <= prev.b_end + 1 and prev.b_start <= m.b_end + 1):
                prev.a_start, prev.a_end = min(prev.a_start, m.a_start), max(prev.a_end, m.a_end)
                prev.b_start, prev.b_end = min(prev.b_start, m.b_start), max(prev.b_end, m.b_end)
                prev.fingerprints += m.fingerprints
                break
        else:
            merged.append(m)
    return merged


def covered_lines(ranges: Sequence[tuple[int, int]]) -> int:
    """Number of distinct lines in some inclusive line ranges."""
    total = 0
    end = 0
    for start, stop in sorted(ranges):
        if stop <= end:
            continue
        total += stop - max(start, end + 1) + 1
        end = stop
    return total
