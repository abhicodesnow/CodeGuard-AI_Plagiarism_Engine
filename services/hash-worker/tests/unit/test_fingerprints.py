"""C++ and Python source → tokens (ast_engine) → winnowed fingerprints (winnowing).

The real tree-sitter parser, no mocks.
"""

from __future__ import annotations

import random
import re

import pytest

from ast_engine import extract_tokens, extract_tokens_with_errors, language_of, tokenize
from cpp_samples import ALICE
from winnowing import fingerprint, get_fingerprints, kgram_hashes, winnow

RENAMED = """\
int main() {
    int x = 0;
    for (int i = 0; i < 10; i++) { x += i; }
    return x;
}
"""

RENAMED_TOO = """\
int main() {
    int total = 7;
    for (int counter = 3; counter < 99; counter++) { total += counter; }
    return total;
}
"""

COMMENTED = """\
// Sums the numbers below ten.
int main() {
    int x = 0;  /* the running total */
    for (int i = 0; i < 10; i++) { x += i; }  // add each one
    /*
     * done
     */
    return x;
}
"""


class TestTokens:
    def test_renaming_identifiers_and_changing_literals_keeps_the_tokens(self) -> None:
        assert extract_tokens(RENAMED) == extract_tokens(RENAMED_TOO)

    def test_comments_are_not_tokens(self) -> None:
        assert extract_tokens(COMMENTED) == extract_tokens(RENAMED)
        assert "comment" not in extract_tokens(COMMENTED)

    def test_every_token_has_the_line_it_starts_on(self) -> None:
        stream = tokenize("int a;\n\nint b; // note\n/* a\n   b */ int c;\n")
        assert len(stream.types) == len(stream.lines) == len(stream)
        assert list(zip(stream.types, stream.lines))[1:5] == [
            ("declaration", 0), ("primitive_type", 0), ("identifier", 0), (";", 0),
        ]
        declarations = [line for t, line in zip(stream.types, stream.lines) if t == "declaration"]
        assert declarations == [0, 2, 4]

    def test_lines_never_go_back(self) -> None:
        lines = tokenize(ALICE).lines
        assert lines == sorted(lines)
        assert lines[-1] == ALICE.count("\n") - 1        # the closing brace of main

    def test_syntax_errors_are_left_out_not_raised(self) -> None:
        tokens, had_errors = extract_tokens_with_errors("int main( { return")
        assert had_errors
        assert isinstance(tokens, list)
        assert not tokenize(RENAMED).had_errors

    def test_an_error_does_not_lose_the_rest_of_the_file(self) -> None:
        # The parser puts everything after the unclosed "(" in an ERROR node
        broken = RENAMED + "int oops( {\n" + ALICE
        stream = tokenize(broken)
        assert stream.had_errors
        assert "ERROR" not in stream.types
        alice = get_fingerprints(extract_tokens(ALICE), 12, 6)
        kept = alice & get_fingerprints(stream.types, 12, 6)
        assert len(kept) >= 0.8 * len(alice)

    def test_tokens_the_parser_invented_are_left_out(self) -> None:
        stream = tokenize("int main() { int x = 1 return x; }")    # no ";" after 1
        assert stream.had_errors
        assert stream.types.count(";") == 1

    def test_empty_source(self) -> None:
        stream = tokenize("")
        assert len(stream) == 0
        assert not stream.had_errors
        assert get_fingerprints(stream.types) == set()

    def test_deeply_nested_code_does_not_recurse(self) -> None:
        depth = 2_000
        source = "int f(int x) {\n" + "if (x) {\n" * depth + "}\n" * depth + "}\n"
        stream = tokenize(source)
        assert not stream.had_errors
        assert len(stream) > 9 * depth

    def test_text_with_lone_surrogates_is_refused(self) -> None:
        with pytest.raises(UnicodeEncodeError):
            tokenize("int x = \ud800;")


def _random_tokens(rng: random.Random, n: int, alphabet: int = 8) -> list[str]:
    return [f"t{rng.randrange(alphabet)}" for _ in range(n)]


PY_ORIGINAL = """\
def average(scores):
    total = 0
    for s in scores:
        total += s
    return total / len(scores)
"""

# Renamed, commented and documented: the same program
PY_DISGUISED = '''\
"""Grade helpers."""


def mean(marks):
    """The mean mark."""
    acc = 7  # running sum
    for m in marks:
        acc += m
    # done
    return acc / len(marks)
'''


class TestPythonTokens:
    def test_renames_comments_and_docstrings_keep_the_tokens(self) -> None:
        assert extract_tokens(PY_DISGUISED, "python") == extract_tokens(PY_ORIGINAL, "python")

    def test_a_string_the_code_uses_still_counts(self) -> None:
        # Only a statement that is nothing but a string is dropped
        assert "py:string" in extract_tokens('print("hello")\n', "python")
        assert extract_tokens('"just a string"\n', "python") == ["py:module"]

    def test_python_and_cpp_never_share_a_token(self) -> None:
        python, cpp = set(extract_tokens(PY_ORIGINAL, "python")), set(extract_tokens(ALICE))
        assert python and cpp and not python & cpp
        assert all(t.startswith("py:") for t in python)

    def test_python_syntax_errors_are_flagged_not_raised(self) -> None:
        assert tokenize("def f(:\n    return 1\n", "python").had_errors

    @pytest.mark.parametrize("path, language", [
        ("alice/solution.py", "python"), ("x/MAIN.PY", "python"),
        ("main.cpp", "cpp"), ("util.h", "cpp"), ("legacy.c", "cpp"), ("README", "cpp"),
    ])
    def test_the_language_comes_from_the_extension(self, path: str, language: str) -> None:
        assert language_of(path) == language


class TestKgramHashes:
    def test_one_hash_per_kgram(self) -> None:
        tokens = _random_tokens(random.Random(1), 50)
        assert len(kgram_hashes(tokens, 5)) == 46
        assert kgram_hashes(tokens[:4], 5) == []

    def test_rolling_hash_equals_hashing_each_kgram_afresh(self) -> None:
        tokens = _random_tokens(random.Random(2), 80)
        rolled = kgram_hashes(tokens, 7)
        assert rolled == [kgram_hashes(tokens[i:i + 7], 7)[0] for i in range(len(rolled))]

    def test_equal_kgrams_hash_equal_and_order_matters(self) -> None:
        assert kgram_hashes(["a", "b", "c", "a", "b"], 2)[0] == kgram_hashes(["x", "a", "b"], 2)[1]
        assert kgram_hashes(["a", "b"], 2) != kgram_hashes(["b", "a"], 2)

    def test_k_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            kgram_hashes(["a"], 0)


class TestWinnow:
    def test_every_window_holds_a_fingerprint(self) -> None:
        rng = random.Random(3)
        for _ in range(50):
            hashes = [rng.randrange(1000) for _ in range(rng.randrange(1, 200))]
            w = rng.randrange(1, 10)
            positions = [p for _, p in winnow(hashes, w)]
            assert positions == sorted(set(positions))
            for start in range(max(len(hashes) - w + 1, 1)):
                assert any(start <= p < start + w for p in positions)

    def test_the_rightmost_minimum_is_chosen(self) -> None:
        assert winnow([5, 1, 3, 1, 4], 5) == [(1, 3)]
        assert winnow([4, 2, 9, 2, 7, 8], 3) == [(2, 1), (2, 3)]

    def test_w_of_one_keeps_every_hash(self) -> None:
        assert winnow([3, 1, 2], 1) == [(3, 0), (1, 1), (2, 2)]

    def test_w_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            winnow([1, 2], 0)

    def test_empty(self) -> None:
        assert winnow([], 4) == []


class TestFingerprintGuarantees:
    """What Schleimer et al. prove for winnowing, on random token sequences."""

    @pytest.mark.parametrize(("k", "w"), [(5, 4), (12, 6)])
    def test_a_shared_run_of_w_plus_k_minus_1_tokens_shares_a_fingerprint(
        self, k: int, w: int,
    ) -> None:
        rng = random.Random(k * 100 + w)
        for _ in range(100):
            run = _random_tokens(rng, w + k - 1, alphabet=20)
            a = _random_tokens(rng, rng.randrange(0, 40)) + run + _random_tokens(rng, 30)
            b = _random_tokens(rng, rng.randrange(0, 40)) + run + _random_tokens(rng, 30)
            assert get_fingerprints(a, k, w) & get_fingerprints(b, k, w)

    def test_no_match_shorter_than_k(self) -> None:
        a = ["a", "b"] * 30          # k-grams "aba…" / "bab…"
        b = ["a", "c"] * 30          # k-grams "aca…" / "cac…"
        assert not get_fingerprints(a, 3, 2) & get_fingerprints(b, 3, 2)

    def test_positions_point_at_their_kgram(self) -> None:
        tokens = extract_tokens(ALICE)
        hashes = kgram_hashes(tokens, 12)
        for h, pos in fingerprint(tokens, 12, 6):
            assert hashes[pos] == h

    def test_a_renamed_copy_has_the_same_fingerprints(self) -> None:
        renamed = re.sub(r"\b(values|total|count|limit|sum|data)\b", lambda m: m[0] + "_2", ALICE)
        assert renamed != ALICE
        assert get_fingerprints(extract_tokens(renamed), 12, 6) == get_fingerprints(
            extract_tokens(ALICE), 12, 6,
        )
