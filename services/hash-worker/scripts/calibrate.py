"""How well does CodeGuard tell copies from independent work?

Runs the detection pipeline on the labelled corpus in ``calibration/`` — one job
per assignment, the way an instructor runs it — and reports precision and
recall against ``calibration/labels.json``.

    python scripts/calibrate.py             # the default settings, assignment by assignment
    python scripts/calibrate.py --grid      # also sweep k, w, the filters and the threshold
    python scripts/calibrate.py --check     # exit 1 if the defaults miss labels.json's targets
                                            # (on the whole classes)

Run it from services/hash-worker. calibration/README.md says what the corpus
is, and what it is not.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import itertools
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import ast_engine  # noqa: E402
import submissions  # noqa: E402
from pipeline import DEFAULT_THRESHOLD, DetectionParams, analyze  # noqa: E402

CORPUS = HERE / "calibration"
SOURCE_SUFFIXES = set(ast_engine.LANGUAGE_OF_EXTENSION)   # C/C++ and Python
FLAG_METRIC = "similarity"   # what pipeline.flag_pairs compares with the threshold


def _cache_tokenizer() -> None:
    """Tokenizing is the slow part, and the grid tokenizes the same files many
    times. (Only when run as a script: importing this module changes nothing.)"""
    submissions.tokenize = functools.lru_cache(maxsize=None)(ast_engine.tokenize)


@dataclass
class Assignment:
    name: str
    files: dict[str, str]                 # "s01/grades.cpp" -> source
    starter: dict[str, str] | None
    copies: set[frozenset[str]]           # pairs of submission names
    names: list[str]


@dataclass
class Pair:
    assignment: str
    a: str
    b: str
    copied: bool
    similarity: float = 0.0
    containment: float = 0.0
    jaccard: float = 0.0
    shared: int = 0

    def score(self, metric: str) -> float:
        return getattr(self, metric)


@dataclass
class Outcome:
    tp: int
    fp: int
    fn: int

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


def _read_tree(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.suffix in SOURCE_SUFFIXES
    }


def load_corpus(root: Path = CORPUS) -> tuple[list[Assignment], dict]:
    labels = json.loads((root / "labels.json").read_text(encoding="utf-8"))
    assignments = []
    for name, info in labels["assignments"].items():
        base = root / name
        files = _read_tree(base / "submissions")
        names = sorted({path.split("/")[0] for path in files})
        copies: set[frozenset[str]] = set()
        for group in info["copies"]:
            for a, b in itertools.combinations(group["members"], 2):
                copies.add(frozenset((a, b)))
        starter = _read_tree(base / info["starter"]) if info.get("starter") else None
        assignments.append(Assignment(name, files, starter, copies, names))
    return assignments, labels


def score_assignment(
    assignment: Assignment,
    params: DetectionParams,
    *,
    use_starter: bool,
) -> list[Pair]:
    """Every pair of the assignment's submissions, with its scores."""
    analysis = analyze(
        assignment.files,
        params=params,
        base_files=assignment.starter if use_starter else None,
    )
    names = [s.name for s in analysis.submissions]
    pairs = {
        frozenset((a, b)): Pair(assignment.name, a, b, frozenset((a, b)) in assignment.copies)
        for a, b in itertools.combinations(names, 2)
    }
    s = analysis.scores
    sim, con, jac = s.similarity, s.containment, s.jaccard
    for p in range(len(s)):
        pair = pairs[frozenset((names[int(s.a[p])], names[int(s.b[p])]))]
        pair.similarity, pair.containment = float(sim[p]), float(con[p])
        pair.jaccard, pair.shared = float(jac[p]), int(s.shared[p])
    return list(pairs.values())


def score_all(
    assignments: list[Assignment], params: DetectionParams, *, use_starter: bool,
) -> list[Pair]:
    return [p for a in assignments for p in score_assignment(a, params, use_starter=use_starter)]


def is_flagged(pair: Pair, metric: str, threshold: float, min_shared: int) -> bool:
    return pair.score(metric) >= threshold and pair.shared >= min_shared


def evaluate(pairs: list[Pair], metric: str, threshold: float, min_shared: int) -> Outcome:
    tp = fp = fn = 0
    for pair in pairs:
        flagged = is_flagged(pair, metric, threshold, min_shared)
        tp += flagged and pair.copied
        fp += flagged and not pair.copied
        fn += pair.copied and not flagged
    return Outcome(tp, fp, fn)


def margin(pairs: list[Pair], metric: str, min_shared: int) -> tuple[float, float]:
    """(weakest copy, strongest independent pair); a pair below min_shared counts as 0."""
    def value(p: Pair) -> float:
        return p.score(metric) if p.shared >= min_shared else 0.0

    copies = [value(p) for p in pairs if p.copied]
    others = [value(p) for p in pairs if not p.copied]
    return (min(copies, default=1.0), max(others, default=0.0))


def best_threshold(pairs: list[Pair], metric: str, min_shared: int) -> tuple[float, Outcome]:
    """The lowest threshold with the best F1 (a pair's own score: one that is
    rounded could end up above it and miss it)."""
    best: tuple[float, Outcome] | None = None
    for t in sorted({p.score(metric) for p in pairs if p.score(metric) > 0}):
        outcome = evaluate(pairs, metric, t, min_shared)
        if best is None or outcome.f1 > best[1].f1:
            best = (t, outcome)
    return best or (1.0, evaluate(pairs, metric, 1.0, min_shared))


# ── Reports ───────────────────────────────────────────────────────────────────


def baseline(assignments: list[Assignment]) -> tuple[Outcome, int]:
    """The previous engine: every file compared on its own, Jaccard >= 0.70 (the
    web UI's old default), comments kept in the tokens, nothing filtered.

    Returns the outcome per pair of submissions (a pair counts as flagged if any
    two of its files were) and the number of flagged pairs that were two files
    of the same submission.
    """
    params = DetectionParams(k=5, w=4, common_fraction=0.0, min_shared=1)   # its k and w
    kept = ast_engine.SKIPPED_NODE_TYPES
    ast_engine.SKIPPED_NODE_TYPES = frozenset()
    _cache_tokenizer()
    try:
        tp = fp = fn = same = 0
        for a in assignments:
            flat = {path.replace("/", "__"): src for path, src in a.files.items()}
            analysis = analyze(flat, params=params)
            owner = [s.name.split("__")[0] for s in analysis.submissions]
            scores = analysis.scores
            flagged: set[frozenset[str]] = set()
            for p in range(len(scores)):
                if scores.jaccard[p] < 0.70:
                    continue
                x, y = owner[int(scores.a[p])], owner[int(scores.b[p])]
                if x == y:
                    same += 1
                else:
                    flagged.add(frozenset((x, y)))
            tp += len(flagged & a.copies)
            fp += len(flagged - a.copies)
            fn += len(a.copies - flagged)
    finally:
        ast_engine.SKIPPED_NODE_TYPES = kept
        _cache_tokenizer()
    return Outcome(tp, fp, fn), same


def _row(label: str, o: Outcome, extra: str = "") -> str:
    return (f"  {label:<48}{o.precision:>9.2f}{o.recall:>8.2f}{f'{o.tp}/{o.tp + o.fn}':>9}"
            f"{o.fp:>8}{extra:>12}")


def report(assignments: list[Assignment], threshold: float) -> dict[str, Outcome]:
    params = DetectionParams()
    print(f"Settings: k={params.k}, w={params.w}; a fingerprint counts only if at most "
          f"max({params.common_minimum}, {params.common_fraction:.0%} of the class) submissions "
          f"have it, and never if all of them do; a pair is flagged when its similarity is at "
          f"least {threshold:.2f} and it shares at least {params.min_shared} fingerprints.\n")

    old, same = baseline(assignments)
    runs = {
        "starter code uploaded": score_all(assignments, params, use_starter=True),
        "no starter code uploaded": score_all(assignments, params, use_starter=False),
    }
    results = {
        label: evaluate(pairs, FLAG_METRIC, threshold, params.min_shared)
        for label, pairs in runs.items()
    }
    # What the filters are worth: the starter code alone, and nothing at all
    unfiltered = dataclasses.replace(params, common_fraction=0.0)
    ablations = {
        "starter code only, no common-code filter":
            score_all(assignments, unfiltered, use_starter=True),
        "neither filter":
            score_all(assignments, unfiltered, use_starter=False),
    }

    print(f"  {'':<48}{'precision':>9}{'recall':>8}{'copies':>9}{'false':>8}{'same-sub.':>12}")
    print(_row("Before (file by file, Jaccard >= 0.70)", old, str(same)))
    for label, outcome in results.items():
        print(_row(f"Now, {label}", outcome, "never"))
    for label, pairs in ablations.items():
        outcome = evaluate(pairs, FLAG_METRIC, threshold, params.min_shared)
        print(_row(f"  ({label})", outcome, "never"))
    print("  (false = independent pairs flagged; same-sub. = flags between two files of one "
          "submission)")

    for label, pairs in runs.items():
        print(f"\n== {label}")
        for a in assignments:
            mine = [p for p in pairs if p.assignment == a.name]
            o = evaluate(mine, FLAG_METRIC, threshold, params.min_shared)
            print(f"  {a.name}: {len(a.names)} submissions, {len(mine)} pairs, "
                  f"{o.tp}/{o.tp + o.fn} copies flagged, {o.fp} false flags")
            ranked = sorted(mine, key=lambda p: -p.similarity)
            closest = [p for p in ranked if not p.copied][:2]     # the most similar independents
            for p in ranked:
                flagged = is_flagged(p, FLAG_METRIC, threshold, params.min_shared)
                if not (p.copied or flagged or any(p is q for q in closest)):
                    continue
                kind = "copy" if p.copied else "independent"
                flag = "flagged" if flagged else "not flagged"
                print(f"    {p.a}-{p.b}  similarity {p.similarity:.2f}  containment "
                      f"{p.containment:.2f}  shared {p.shared:>3}   {kind}, {flag}")

    copies = [p for p in runs["starter code uploaded"] if p.copied]
    dropped = [p for p in copies if p.jaccard < 0.5]
    print(f"\n== Why every pair is scored exactly: a MinHash LSH pre-filter tuned to Jaccard "
          f"0.5, like the previous engine's, is built to drop {len(dropped)} of the "
          f"{len(copies)} copies before "
          f"they are scored (Jaccard of the same fingerprints):")
    for p in dropped:
        print(f"    {p.assignment} {p.a}-{p.b}: Jaccard {p.jaccard:.2f} "
              f"(similarity {p.similarity:.2f})")
    return results


def small_classes(
    assignments: list[Assignment],
    threshold: float,
    *,
    sizes: tuple[int, ...] = (3, 4, 5, 6, 7),
    samples: int = 20,
    seed: int = 7,
) -> None:
    """Classes of n submissions, cut out of the corpus's in up to *samples*
    ways each. The common-code filter's minimum matters most here."""
    params = DetectionParams()
    rng = random.Random(seed)
    print(f"\n== Smaller classes: every assignment cut down to n submissions, in up to "
          f"{samples} ways each (the same ways every run)")
    print(f"  {'':<18}{'starter code uploaded':>26}{'no starter code':>26}")
    print(f"  {'n':>3}{'classes':>8}{'copies':>7}" + f"{'precision':>11}{'recall':>8}{'false':>7}" * 2)
    for n in sizes:
        classes = []
        for a in assignments:
            ways = list(itertools.combinations(a.names, n))
            rng.shuffle(ways)
            for keep in map(set, ways[:samples]):
                classes.append(Assignment(
                    name=a.name,
                    files={p: src for p, src in a.files.items() if p.split("/")[0] in keep},
                    starter=a.starter,
                    copies={c for c in a.copies if c <= keep},
                    names=sorted(keep),
                ))
        cells = ""
        for use_starter in (True, False):
            pairs = score_all(classes, params, use_starter=use_starter)
            o = evaluate(pairs, FLAG_METRIC, threshold, params.min_shared)
            cells += f"{o.precision:>11.2f}{o.recall:>8.2f}{o.fp:>7}"
        print(f"  {n:>3}{len(classes):>8}{sum(len(c.copies) for c in classes):>7}{cells}")
    print("  (copies = pairs of copies among those classes; false = independent pairs flagged)")


def grid(assignments: list[Assignment]) -> None:
    print("\n== Grid: best F1 of each setting, at its best threshold")
    print(f"  {'filters':<16}{'k':>3}{'w':>3}  {'score':<12}{'F1':>6}{'P':>6}{'R':>6}{'at':>7}"
          f"{'weakest copy':>14}{'top indep.':>12}")
    defaults = DetectionParams()
    modes = {
        "none": (False, 0.0),
        "common": (False, defaults.common_fraction),
        "starter": (True, 0.0),
        "starter+common": (True, defaults.common_fraction),
    }
    for (mode, (use_starter, fraction)), k, w in itertools.product(
        modes.items(), (5, 8, 10, 12, 15), (4, 6, 8, 10),
    ):
        params = dataclasses.replace(defaults, k=k, w=w, common_fraction=fraction)
        pairs = score_all(assignments, params, use_starter=use_starter)
        for metric in ("similarity", "containment"):
            t, o = best_threshold(pairs, metric, params.min_shared)
            low, high = margin(pairs, metric, params.min_shared)
            print(f"  {mode:<16}{k:>3}{w:>3}  {metric:<12}{o.f1:>6.2f}{o.precision:>6.2f}"
                  f"{o.recall:>6.2f}{t:>7.2f}{low:>14.2f}{high:>12.2f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                        help=f"similarity threshold to evaluate (default {DEFAULT_THRESHOLD})")
    parser.add_argument("--grid", action="store_true", help="sweep k, w, filters and threshold")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if the defaults miss the targets in labels.json")
    args = parser.parse_args()

    _cache_tokenizer()
    assignments, labels = load_corpus()
    n_pairs = sum(len(a.names) * (len(a.names) - 1) // 2 for a in assignments)
    print(f"Corpus: {len(assignments)} assignments, "
          f"{sum(len(a.names) for a in assignments)} submissions, {n_pairs} pairs of "
          f"submissions, {sum(len(a.copies) for a in assignments)} of them copies.")

    results = report(assignments, args.threshold)
    small_classes(assignments, args.threshold)
    if args.grid:
        grid(assignments)

    if args.check:
        targets = labels["targets"]
        failures = [
            f"{label}: {name} {getattr(outcome, name):.2f} is below {targets[name]:.2f}"
            for label, outcome in results.items()
            for name in ("precision", "recall")
            if getattr(outcome, name) < targets[name]
        ]
        if failures:
            print("\nCHECK FAILED\n  " + "\n  ".join(failures))
            return 1
        print(f"\nCheck passed: precision >= {targets['precision']:.2f} and recall >= "
              f"{targets['recall']:.2f}, with and without the starter code.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
