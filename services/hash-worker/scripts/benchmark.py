"""
Codeguard scale benchmark — N synthetic C++ submissions with planted clones.

Usage (from services/hash-worker):
    python scripts/benchmark.py [--n 500] [--threshold 0.40]

Every file is a submission of its own (they sit at the top level of the
"upload"): random programs, and 20 of them copied with every name changed.
The benchmark times each stage of the pipeline and checks that exactly the
planted copies are flagged. Every pair of submissions is scored exactly, with
one sparse matrix product. How well real copies are told from independent work
is measured by scripts/calibrate.py instead.
"""

from __future__ import annotations

import argparse
import random
import re
import sys
import time
from pathlib import Path

# The worker's modules live one directory up (installed or not).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import (  # noqa: E402
    DEFAULT_THRESHOLD,
    DetectionParams,
    build_submissions,
    compare_submissions,
    flag_pairs,
)


def generate_cpp(seed: int, variant: int = 0) -> tuple[str, str]:
    """A synthetic C++ submission: ``(file name, source)``.

    variant 0 is a random program, variant 1 the same program with every name
    changed (a planted clone of variant 0), variant 2 an unrelated random program.
    """
    if variant == 0:
        return f"orig_{seed:04d}.cpp", random_program(random.Random(seed))
    if variant == 1:
        renamed = re.sub(
            r"\b([pvgf])(\d+)\b",
            lambda m: f"{'xyzw'['pvgf'.index(m.group(1))]}_{m.group(2)}_{seed}",
            random_program(random.Random(seed)),
        )
        return f"clone_{seed:04d}.cpp", renamed
    return f"diff_{seed:04d}.cpp", random_program(random.Random(seed + 10_000))


_BINARY = ("+", "-", "*", "/", "%", "<", ">", "<=", ">=", "==", "!=", "&&", "||", "&", "|", "^")
_ASSIGN = ("=", "+=", "-=", "*=", "/=")


def _expr(rng: random.Random, names: list[str], depth: int) -> str:
    roll = rng.random()
    if depth <= 0 or roll < 0.3:
        return rng.choice(names) if rng.random() < 0.6 else str(rng.randint(0, 99))
    if roll < 0.75:
        return f"{_expr(rng, names, depth - 1)} {rng.choice(_BINARY)} {_expr(rng, names, depth - 1)}"
    if roll < 0.85:
        return f"{rng.choice(('-', '!', '~'))}({_expr(rng, names, depth - 1)})"
    args = ", ".join(_expr(rng, names, depth - 1) for _ in range(rng.randint(0, 3)))
    return f"f{rng.randint(0, 9)}({args})"


def _block(rng: random.Random, names: list[str], depth: int, indent: str) -> list[str]:
    lines: list[str] = []
    for _ in range(rng.randint(2, 6)):
        roll = rng.random()
        if depth > 0 and roll < 0.15:
            lines.append(f"{indent}if ({_expr(rng, names, 2)}) {{")
            lines += _block(rng, names, depth - 1, indent + "    ")
            lines.append(f"{indent}}}")
        elif depth > 0 and roll < 0.25:
            i = rng.choice(names)
            lines.append(f"{indent}for ({i} = {_expr(rng, names, 1)}; {i} {rng.choice(('<', '<=', '!='))} "
                         f"{_expr(rng, names, 1)}; {i}{rng.choice(('++', '--', ' += 2'))}) {{")
            lines += _block(rng, names, depth - 1, indent + "    ")
            lines.append(f"{indent}}}")
        elif depth > 0 and roll < 0.32:
            lines.append(f"{indent}while ({_expr(rng, names, 2)}) {{")
            lines += _block(rng, names, depth - 1, indent + "    ")
            lines.append(f"{indent}}}")
        elif roll < 0.45:
            name = f"v{len(names)}"
            lines.append(f"{indent}{rng.choice(('int', 'long', 'double', 'auto'))} {name} = "
                         f"{_expr(rng, names, 3)};")
            names.append(name)
        elif roll < 0.55:
            lines.append(f"{indent}f{rng.randint(0, 9)}({_expr(rng, names, 2)});")
        else:
            lines.append(f"{indent}{rng.choice(names)} {rng.choice(_ASSIGN)} {_expr(rng, names, 3)};")
    return lines


def random_program(rng: random.Random) -> str:
    """A program of a few random functions: independent work that shares no
    more with other random programs than chance (and C++ syntax) gives."""
    lines = ["#include <cstdio>", ""]
    for fn in range(rng.randint(3, 6)):
        params = [f"p{j}" for j in range(rng.randint(1, 3))]
        lines.append(f"int g{fn}({', '.join('int ' + p for p in params)}) {{")
        lines += _block(rng, list(params), 2, "    ")
        lines.append(f"    return {_expr(rng, params, 2)};")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Codeguard scale benchmark")
    parser.add_argument("--n", type=int, default=500, help="Number of submissions")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                        help=f"similarity threshold (default {DEFAULT_THRESHOLD})")
    args = parser.parse_args()

    n = args.n
    threshold = args.threshold
    num_planted = min(20, n // 2)
    params = DetectionParams()

    print(f"Generating {n} synthetic C++ submissions ({num_planted} planted pairs)...")

    files: dict[str, str] = {}
    planted_pairs: set[frozenset[str]] = set()
    for i in range(num_planted):
        orig_name, orig_code = generate_cpp(seed=i, variant=0)
        clone_name, clone_code = generate_cpp(seed=i, variant=1)
        files[orig_name] = orig_code
        files[clone_name] = clone_code
        planted_pairs.add(frozenset((orig_name, clone_name)))
    for i in range(n - len(files)):
        name, code = generate_cpp(seed=num_planted + i, variant=2)
        files[name] = code

    t0 = time.perf_counter()
    submissions, skipped, parsed = build_submissions(files, k=params.k, w=params.w)
    t1 = time.perf_counter()
    analysis = compare_submissions(
        submissions, params=params, skipped=skipped, files_parsed=parsed,
    )
    t2 = time.perf_counter()
    flagged = flag_pairs(analysis, threshold)
    t3 = time.perf_counter()

    found = {frozenset((f.a.name, f.b.name)) for f in flagged}
    detected = len(planted_pairs & found)
    false_flags = len(found - planted_pairs)
    total_pairs = analysis.total_pairs

    print(f"""
    === Codeguard scale benchmark ===
    Submissions          : {len(submissions)} ({parsed} files, {len(skipped)} skipped)
    Parse + fingerprint  : {t1 - t0:.3f}s ({(t1 - t0) / max(parsed, 1) * 1000:.2f} ms per file)
    Filter + score       : {t2 - t1:.3f}s, every pair exactly
    Flag + locate        : {t3 - t2:.3f}s

    Pairs of submissions : {total_pairs}
    Sharing fingerprints : {len(analysis.scores)} (the only ones the scoring touches)
    Common fingerprints  : {analysis.filters.common_fingerprints} dropped (in more than \
{analysis.filters.common_limit} submissions)
    Flagged pairs        : {len(flagged)} (similarity >= {threshold})
    Planted pairs found  : {detected} / {num_planted}
    Other pairs flagged  : {false_flags}
    """)


if __name__ == "__main__":
    main()
