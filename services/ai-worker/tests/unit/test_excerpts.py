"""excerpt_source: what the LLM sees of a long submission."""

from handler import excerpt_source

SOURCE = "\n".join(f"line {i:03d} " + "x" * 20 for i in range(1, 301))   # 300 lines, ~30 chars each


def test_a_source_that_fits_is_sent_whole():
    assert excerpt_source("int main() {}\n", [(1, 1)], 4000) == "int main() {}\n"


def test_without_matches_the_start_is_sent():
    out = excerpt_source(SOURCE, [], 300)
    assert out.startswith("line 001")
    assert out.endswith("... [truncated]")


def test_matching_passages_are_sent_with_context_and_gaps_marked():
    out = excerpt_source(SOURCE, [(100, 104), (200, 201)], 1000)
    lines = out.split("\n")
    assert lines[0] == "// ... lines 1-97 not shown ..."
    assert lines[1].startswith("line 098")            # two lines of context
    assert "line 106" in out and "line 107" not in out
    assert "// ... lines 107-197 not shown ..." in lines
    assert "line 203" in out
    assert lines[-1] == "// ... lines 204-300 not shown ..."
    assert len(out) <= 1000


def test_longest_passages_win_when_not_all_fit():
    out = excerpt_source(SOURCE, [(10, 11), (50, 70)], 750)
    assert "line 060" in out                           # the long passage
    assert "line 010" not in out                       # the short one did not fit


def test_a_passage_longer_than_the_budget_is_cut():
    out = excerpt_source(SOURCE, [(20, 200)], 600)
    assert out.split("\n")[1].startswith("line 018")
    assert len(out) <= 700
    assert out.endswith("not shown ...")
