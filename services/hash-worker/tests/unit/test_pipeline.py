"""The detection pipeline on small classes where who copied from whom is known.

What instructors are promised: starter code and boilerplate don't cause flags,
the files of one submission are never compared with each other, and a copy is
flagged with the passages that match. (test_calibration.py measures precision
and recall on a larger labelled corpus.)
"""

from __future__ import annotations

import re

import pytest

from cpp_samples import (
    ALICE,
    CAROL,
    CLASS,
    DAVE_OWN,
    ERIN_OWN,
    FRANK,
    STARTER,
    STARTER_CLASS,
)
from pipeline import (
    DEFAULT_THRESHOLD,
    Analysis,
    DetectionParams,
    FlaggedPair,
    analyze,
    build_submissions,
    flag_pairs,
)

PARAMS = DetectionParams()


def _run(
    files: dict[str, str],
    *,
    base: dict[str, str] | None = None,
    params: DetectionParams = PARAMS,
    threshold: float = DEFAULT_THRESHOLD,
) -> tuple[Analysis, list[FlaggedPair]]:
    analysis = analyze(files, params=params, base_files=base)
    return analysis, flag_pairs(analysis, threshold)


def _names(flagged: list[FlaggedPair]) -> list[tuple[str, str]]:
    return [(f.a.name, f.b.name) for f in flagged]


def _text(document: str, start: int, end: int) -> str:
    return "\n".join(document.split("\n")[start - 1:end])


class TestSubmissionsAreCompared:
    def test_each_top_level_folder_is_one_submission(self) -> None:
        analysis = analyze(CLASS, params=PARAMS)
        assert [s.name for s in analysis.submissions] == ["alice", "bob", "carol"]
        assert analysis.submissions[0].files == ["main.cpp", "main_old.cpp"]
        assert analysis.files_parsed == 5
        assert analysis.total_pairs == 3

    def test_files_of_one_submission_are_never_compared(self) -> None:
        # alice's two files are identical: compared with each other they'd score 1.0
        files = {"alice/main.cpp": ALICE, "alice/main_old.cpp": ALICE, "carol/main.cpp": CAROL}
        analysis, flagged = _run(files, threshold=0.0)
        assert [s.name for s in analysis.submissions] == ["alice", "carol"]
        assert flagged == []

    def test_a_copy_split_across_files_is_flagged(self) -> None:
        # bob renamed everything in alice's code and moved the functions into stats.h
        _, flagged = _run(CLASS)
        assert _names(flagged) == [("alice", "bob")]
        pair = flagged[0]
        assert pair.similarity > 0.9
        assert pair.containment > 0.9
        assert pair.shared >= PARAMS.min_shared
        assert pair.size_a >= pair.shared and pair.size_b >= pair.shared

    def test_independent_work_is_not_flagged(self) -> None:
        analysis, flagged = _run(CLASS)
        carol = [s.name for s in analysis.submissions].index("carol")
        assert all("carol" not in names for names in _names(flagged))
        for p in range(len(analysis.scores)):
            if carol in (analysis.scores.a[p], analysis.scores.b[p]):
                assert analysis.scores.similarity[p] < 0.1


class TestMatchingPassages:
    def test_matches_point_at_the_copied_code(self) -> None:
        _, flagged = _run(CLASS)
        pair = flagged[0]
        passages = [
            (_text(pair.a.document, m.a_start, m.a_end), _text(pair.b.document, m.b_start, m.b_end))
            for m in pair.matches
        ]
        # The helper functions (alice's main.cpp → bob's stats.h) ...
        assert any("int sum_of_squares(" in a and "int squares(" in b for a, b in passages)
        # ... and main (alice's main.cpp → bob's main.cpp)
        assert any("data.push_back(x);" in a and "input.push_back(value);" in b
                   for a, b in passages)
        # Nothing of carol's is in them
        assert not any("palindrome" in a + b for a, b in passages)

    def test_match_lines_are_inside_the_documents(self) -> None:
        _, flagged = _run(CLASS)
        pair = flagged[0]
        assert pair.matches
        for m in pair.matches:
            assert 1 <= m.a_start <= m.a_end <= pair.a.line_count
            assert 1 <= m.b_start <= m.b_end <= pair.b.line_count

    def test_most_of_a_copy_is_covered(self) -> None:
        _, flagged = _run(CLASS)
        pair = flagged[0]
        assert pair.matched_lines_a >= 0.75 * pair.a.line_count
        assert pair.matched_lines_b >= 0.75 * pair.b.line_count


class TestStarterCode:
    def test_shared_starter_code_alone_flags_a_pair(self) -> None:
        # Why it has to be uploaded: dave and erin share nothing but the starter code
        _, flagged = _run(STARTER_CLASS)
        assert _names(flagged) == [("dave", "erin")]

    def test_uploaded_starter_code_is_removed(self) -> None:
        analysis, flagged = _run(STARTER_CLASS, base={"starter/table.cpp": STARTER})
        assert flagged == []
        assert analysis.filters.base_fingerprints and analysis.filters.base_fingerprints > 50

    def test_a_copy_is_still_flagged_with_the_starter_code_removed(self) -> None:
        copied = re.sub(r"\bcolumn_sums\b", "sum_columns", DAVE_OWN).replace("sums", "totals")
        files = {**STARTER_CLASS, "gwen/table.cpp": STARTER + copied}
        _, flagged = _run(files, base={"starter.cpp": STARTER})
        assert _names(flagged) == [("dave", "gwen")]


class TestCommonCode:
    BOILERPLATE_CLASS = {
        "alice/t.cpp": STARTER + ALICE,
        "carol/t.cpp": STARTER + CAROL,
        "dave/t.cpp": STARTER + DAVE_OWN,
        "erin/t.cpp": STARTER + ERIN_OWN,
        "frank/t.cpp": STARTER + FRANK,
    }

    def test_code_every_submission_has_does_not_flag(self) -> None:
        # Nobody uploaded the starter code, but all 5 have it
        analysis, flagged = _run(self.BOILERPLATE_CLASS)
        assert flagged == []
        assert analysis.filters.common_limit == 4
        assert analysis.filters.common_fingerprints > 50

    def test_without_the_filter_it_would_flag_every_pair(self) -> None:
        params = DetectionParams(common_fraction=0.0)
        _, flagged = _run(self.BOILERPLATE_CLASS, params=params)
        assert len(flagged) == 10


class TestFlagging:
    def test_most_similar_pair_first(self) -> None:
        dan = re.sub(r"\b(line|word|best|current)\b", lambda m: m[0] + "_", CAROL)
        _, flagged = _run({**CLASS, "dan/main.cpp": dan})
        assert _names(flagged) == [("carol", "dan"), ("alice", "bob")]
        assert flagged[0].similarity >= flagged[1].similarity

    def test_too_few_shared_fingerprints_never_flag(self) -> None:
        _, flagged = _run(CLASS, params=DetectionParams(min_shared=10_000), threshold=0.0)
        assert flagged == []

    def test_threshold(self) -> None:
        _, flagged = _run(CLASS, threshold=0.99)
        assert flagged == []


class TestBuildSubmissions:
    def test_unusable_files_are_skipped_with_a_reason(self) -> None:
        files = {
            "alice/main.cpp": ALICE,
            "alice/huge.cpp": "int x = 0;\n" * 1_000,
            "bob/main.cpp": "int x = \ud800;",          # not text: bob has nothing left
            "carol/main.cpp": CAROL,
        }
        subs, skipped, parsed = build_submissions(files, k=12, w=6, max_bytes=5_000)
        assert [s.name for s in subs] == ["alice", "carol"]
        assert subs[0].files == ["main.cpp"]
        assert skipped == ["alice/huge.cpp: larger than 5000 bytes", "bob/main.cpp: not valid text"]
        assert parsed == 2

    def test_a_file_with_syntax_errors_is_still_compared(self) -> None:
        subs, skipped, _ = build_submissions(
            {"a/x.cpp": ALICE + "\nint broken( {\n", "b/x.cpp": CAROL}, k=12, w=6,
        )
        assert skipped == []
        assert subs[0].syntax_error_files == ["x.cpp"]

    def test_no_files(self) -> None:
        analysis = analyze({}, params=PARAMS)
        assert analysis.submissions == []
        assert analysis.total_pairs == 0
        assert flag_pairs(analysis, 0.0) == []


class TestDetectionParams:
    @pytest.mark.parametrize("kwargs", [
        {"k": 0}, {"w": 0}, {"common_fraction": -0.1}, {"common_fraction": 1.5},
        {"common_minimum": 1}, {"min_shared": 0},
    ])
    def test_out_of_range_settings_are_refused(self, kwargs: dict[str, float]) -> None:
        with pytest.raises(ValueError):
            DetectionParams(**kwargs)

    def test_defaults(self) -> None:
        assert (PARAMS.k, PARAMS.w, PARAMS.common_fraction, PARAMS.common_minimum,
                PARAMS.min_shared) == (12, 6, 0.3, 5, 10)
        assert PARAMS.max_gap == 3 * (12 + 6)
        assert DEFAULT_THRESHOLD == 0.40
