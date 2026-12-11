"""Filters, exact pair scores and matching passages (comparator.py)."""

from __future__ import annotations

import itertools
import random

import pytest

from comparator import (
    Match,
    common_limit,
    containment,
    covered_lines,
    filter_fingerprints,
    find_matches,
    jaccard,
    score_pairs,
    similarity,
)
from submissions import Submission


class TestScores:
    def test_formulas(self) -> None:
        a, b = {1, 2, 3, 4}, {3, 4, 5, 6, 7, 8}
        assert similarity(a, b) == pytest.approx(2 * 2 / 10)
        assert jaccard(a, b) == pytest.approx(2 / 8)
        assert containment(a, b) == pytest.approx(2 / 4)

    def test_a_copy_padded_with_extra_code_keeps_its_containment(self) -> None:
        original = set(range(100))
        padded = original | set(range(1000, 1300))
        assert containment(original, padded) == 1.0
        assert similarity(original, padded) == pytest.approx(0.4)

    def test_empty_sets_score_zero(self) -> None:
        for score in (similarity, jaccard, containment):
            assert score(set(), set()) == 0.0
            assert score({1}, set()) == 0.0


class TestCommonLimit:
    @pytest.mark.parametrize(("n", "expected"), [
        (2, None),     # two submissions: nothing tells common code from copied code
        (3, 2),        # never all n
        (5, 4),
        (6, 5),        # the minimum: code 5 students share still counts
        (10, 5),
        (20, 6),       # 30% of a large class
        (100, 30),
    ])
    def test_limit(self, n: int, expected: int | None) -> None:
        assert common_limit(n, 0.3, 5) == expected

    def test_a_fraction_of_zero_turns_the_filter_off(self) -> None:
        assert common_limit(100, 0.0, 5) is None


class TestFilterFingerprints:
    def test_starter_code_is_removed_from_every_submission(self) -> None:
        sets, stats = filter_fingerprints([{1, 2, 10}, {1, 2, 20}], base={1, 2, 3})
        assert sets == [{10}, {20}]
        assert stats.base_fingerprints == 3
        assert stats.common_limit is None

    def test_fingerprints_in_more_submissions_than_the_limit_are_removed(self) -> None:
        # 6 submissions: the limit is 5, so a fingerprint all 6 have goes
        sets = [{0, 1, 100 + i} for i in range(6)]
        sets[0].add(50)
        sets[1].add(50)
        filtered, stats = filter_fingerprints(sets, common_fraction=0.3, common_minimum=5)
        assert stats.common_limit == 5
        assert stats.common_fingerprints == 2            # 0 and 1
        assert filtered[0] == {100, 50}
        assert filtered[5] == {105}

    def test_input_sets_are_not_changed(self) -> None:
        sets = [{1, 2}, {1, 2}, {1, 3}]
        filter_fingerprints(sets, base={1}, common_fraction=0.3, common_minimum=2)
        assert sets == [{1, 2}, {1, 2}, {1, 3}]

    def test_without_starter_code_none_is_reported(self) -> None:
        _, stats = filter_fingerprints([{1}, {2}])
        assert stats.base_fingerprints is None
        assert stats.common_fingerprints == 0


class TestScorePairs:
    def test_matches_brute_force(self) -> None:
        rng = random.Random(11)
        sets = [{rng.randrange(400) for _ in range(rng.randrange(0, 60))} for _ in range(40)]
        scores = score_pairs(sets)

        expected = {
            (i, j): len(sets[i] & sets[j])
            for i, j in itertools.combinations(range(len(sets)), 2)
            if sets[i] & sets[j]
        }
        got = {(int(a), int(b)): int(s) for a, b, s in zip(scores.a, scores.b, scores.shared)}
        assert got == expected
        assert list(zip(scores.a, scores.b)) == sorted(zip(scores.a, scores.b))

        for p, (i, j) in enumerate(zip(scores.a, scores.b)):
            assert scores.similarity[p] == pytest.approx(similarity(sets[i], sets[j]))
            assert scores.jaccard[p] == pytest.approx(jaccard(sets[i], sets[j]))
            assert scores.containment[p] == pytest.approx(containment(sets[i], sets[j]))

    def test_pairs_that_share_nothing_are_left_out(self) -> None:
        scores = score_pairs([{1, 2}, {3, 4}, {2, 5}])
        assert len(scores) == 1
        assert (int(scores.a[0]), int(scores.b[0]), int(scores.shared[0])) == (0, 2, 1)

    @pytest.mark.parametrize("sets", [[], [{1, 2}], [set(), set()]])
    def test_nothing_to_compare(self, sets: list[set[int]]) -> None:
        assert len(score_pairs(sets)) == 0


def _submission(name: str, hashes: list[int], positions: list[int], lines: list[int]) -> Submission:
    """A submission whose fingerprint i starts at token positions[i] on lines[i]
    and ends one line later."""
    return Submission(
        name=name, files=[f"{name}.cpp"], document="",
        hashes=hashes, positions=positions,
        start_lines=lines, end_lines=[line + 1 for line in lines],
    )


class TestFindMatches:
    def test_a_moved_block_is_one_match(self) -> None:
        a = _submission("a", [1, 2, 3, 4, 5], [0, 5, 10, 15, 20], [1, 2, 3, 4, 5])
        b = _submission("b", [9, 1, 2, 3, 4, 5], [0, 100, 104, 109, 115, 121],
                        [1, 40, 41, 42, 43, 44])
        matches = find_matches(a, b, {1, 2, 3, 4, 5}, max_gap=20)
        assert [m.as_event() for m in matches] == [
            {"startA": 1, "endA": 6, "startB": 40, "endB": 45},
        ]
        assert matches[0].fingerprints == 5

    def test_a_long_gap_splits_the_match(self) -> None:
        a = _submission("a", [1, 2, 3, 4], [0, 5, 500, 505], [1, 2, 30, 31])
        b = _submission("b", [1, 2, 3, 4], [0, 5, 10, 15], [1, 2, 3, 4])
        matches = find_matches(a, b, {1, 2, 3, 4}, max_gap=20)
        assert [(m.a_start, m.a_end, m.b_start, m.b_end) for m in matches] == [
            (1, 3, 1, 3), (30, 32, 3, 5),
        ]

    def test_one_shared_fingerprint_is_not_a_match(self) -> None:
        a = _submission("a", [1, 2], [0, 500], [1, 20])
        b = _submission("b", [2, 1], [0, 500], [1, 20])
        assert find_matches(a, b, {1, 2}, max_gap=20) == []

    def test_a_fingerprint_repeated_too_often_is_not_chained(self) -> None:
        hashes = [7] * 10 + [1]
        a = _submission("a", hashes, list(range(0, 55, 5)), list(range(1, 12)))
        b = _submission("b", hashes, list(range(0, 55, 5)), list(range(1, 12)))
        assert find_matches(a, b, {7, 1}, max_gap=20, max_occurrences=8) == []
        assert find_matches(a, b, {7, 1}, max_gap=20, max_occurrences=10) != []

    def test_matches_that_overlap_are_merged(self) -> None:
        # A's block matches B twice, with the second copy overlapping the first
        a = _submission("a", [1, 2, 3], [0, 5, 10], [1, 2, 3])
        b = _submission("b", [1, 2, 3, 1, 2, 3], [0, 5, 10, 13, 18, 23],
                        [1, 2, 3, 3, 4, 5])
        matches = find_matches(a, b, {1, 2, 3}, max_gap=20)
        assert [(m.a_start, m.a_end, m.b_start, m.b_end) for m in matches] == [(1, 4, 1, 6)]

    def test_only_shared_fingerprints_count(self) -> None:
        a = _submission("a", [1, 2, 3], [0, 5, 10], [1, 2, 3])
        b = _submission("b", [1, 2, 3], [0, 5, 10], [1, 2, 3])
        assert find_matches(a, b, set(), max_gap=20) == []


class TestCoveredLines:
    def test_overlapping_ranges_count_once(self) -> None:
        assert covered_lines([(1, 3), (2, 5), (10, 10)]) == 6
        assert covered_lines([(5, 9), (1, 2), (6, 7)]) == 7

    def test_no_ranges(self) -> None:
        assert covered_lines([]) == 0


def test_match_event_keys() -> None:
    assert Match(1, 2, 3, 4, fingerprints=2).as_event() == {
        "startA": 1, "endA": 2, "startB": 3, "endB": 4,
    }
