"""The calibration benchmark: the default settings meet the precision and recall
targets in calibration/labels.json on the labelled corpus (whole classes, with
and without the starter code). ``python scripts/calibrate.py`` prints the
details; calibration/README.md explains the corpus.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from pipeline import DEFAULT_THRESHOLD, DetectionParams, analyze, flag_pairs

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "calibrate.py"


@pytest.fixture(scope="module")
def calibrate() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("calibrate", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["calibrate"] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("calibrate", None)


@pytest.mark.parametrize("use_starter", [True, False], ids=["starter code", "no starter code"])
def test_defaults_meet_the_targets(calibrate: ModuleType, use_starter: bool) -> None:
    assignments, labels = calibrate.load_corpus()
    targets = labels["targets"]
    params = DetectionParams()
    pairs = calibrate.score_all(assignments, params, use_starter=use_starter)
    outcome = calibrate.evaluate(pairs, calibrate.FLAG_METRIC, DEFAULT_THRESHOLD, params.min_shared)

    assert outcome.tp + outcome.fn == sum(len(a.copies) for a in assignments) > 0
    assert outcome.precision >= targets["precision"], outcome
    assert outcome.recall >= targets["recall"], outcome


def test_the_benchmark_flags_what_the_pipeline_flags(calibrate: ModuleType) -> None:
    """calibrate.py decides "flagged" itself, from the scores: it must agree with
    pipeline.flag_pairs, or the benchmark measures something else."""
    assignments, _ = calibrate.load_corpus()
    params = DetectionParams()
    for assignment in assignments:
        pairs = calibrate.score_assignment(assignment, params, use_starter=True)
        benchmark = {
            frozenset((p.a, p.b)) for p in pairs
            if calibrate.is_flagged(p, calibrate.FLAG_METRIC, DEFAULT_THRESHOLD, params.min_shared)
        }
        analysis = analyze(assignment.files, params=params, base_files=assignment.starter)
        pipeline = {frozenset((f.a.name, f.b.name)) for f in flag_pairs(analysis, DEFAULT_THRESHOLD)}
        assert benchmark == pipeline, assignment.name


def test_every_labelled_submission_is_in_the_corpus(calibrate: ModuleType) -> None:
    assignments, labels = calibrate.load_corpus()
    for assignment in assignments:
        labelled = {name for pair in assignment.copies for name in pair}
        assert labelled <= set(assignment.names), assignment.name
        assert len(assignment.names) >= 5, assignment.name
