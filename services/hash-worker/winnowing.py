"""Winnowing: a small, position-aware set of fingerprints per token sequence.

Every run of *k* consecutive tokens (a k-gram) is hashed; in each window of
*w* consecutive k-gram hashes the smallest is kept (the rightmost one on a
tie), each selected position once. Two sequences that share a run of at least
``w + k - 1`` tokens are guaranteed to share a fingerprint for it, and no match
shorter than *k* tokens is ever reported (Schleimer, Wilkerson & Aiken,
"Winnowing: local algorithms for document fingerprinting", SIGMOD 2003).

The fingerprints keep the position of their k-gram, so a match can be traced
back to the lines it came from.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from functools import lru_cache

_MOD = (1 << 61) - 1                  # Mersenne prime
_BASE = 0x1F3D5B79                    # odd, far from 0 and _MOD


@lru_cache(maxsize=4096)
def _token_value(token: str) -> int:
    """A well-spread value in [1, _MOD) for a token type, stable across processes."""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") % (_MOD - 1) + 1


def kgram_hashes(tokens: Sequence[str], k: int) -> list[int]:
    """Rolling hash of every k-gram: ``hashes[i]`` covers ``tokens[i:i + k]``."""
    if k < 1:
        raise ValueError(f"k must be at least 1, got {k}")
    n = len(tokens)
    if n < k:
        return []
    values = [_token_value(t) for t in tokens]
    top = pow(_BASE, k - 1, _MOD)       # weight of the token leaving the window

    h = 0
    for v in values[:k]:
        h = (h * _BASE + v) % _MOD
    hashes = [h]
    for i in range(k, n):
        h = ((h - values[i - k] * top) * _BASE + values[i]) % _MOD
        hashes.append(h)
    return hashes


def winnow(hashes: Sequence[int], w: int) -> list[tuple[int, int]]:
    """Select fingerprints from k-gram hashes: ``(hash, position)`` pairs.

    In each window of *w* hashes the minimum is selected, the rightmost one on
    a tie; a position is recorded once even if several windows select it.
    Positions come out in increasing order. With fewer than *w* hashes the
    minimum of all of them is the one fingerprint.
    """
    if w < 1:
        raise ValueError(f"w must be at least 1, got {w}")
    n = len(hashes)
    if n == 0:
        return []
    if w == 1:
        return [(h, i) for i, h in enumerate(hashes)]
    if n <= w:
        smallest = min(hashes)
        return [(smallest, _rightmost(hashes, smallest, 0, n))]

    selected: list[tuple[int, int]] = []
    previous = -1
    for start in range(n - w + 1):
        smallest = min(hashes[start:start + w])
        pos = _rightmost(hashes, smallest, start, start + w)
        if pos != previous:
            selected.append((smallest, pos))
            previous = pos
    return selected


def _rightmost(hashes: Sequence[int], value: int, start: int, stop: int) -> int:
    for i in range(stop - 1, start - 1, -1):
        if hashes[i] == value:
            return i
    raise ValueError("value not in range")  # pragma: no cover — callers pass the min


def fingerprint(tokens: Sequence[str], k: int = 5, w: int = 4) -> list[tuple[int, int]]:
    """``(hash, position)`` of every fingerprint of *tokens*, by position."""
    return winnow(kgram_hashes(tokens, k), w)


def get_fingerprints(tokens: Sequence[str], k: int = 5, w: int = 4) -> set[int]:
    """The set of fingerprint hashes of *tokens* (positions dropped)."""
    return {h for h, _ in fingerprint(tokens, k, w)}
