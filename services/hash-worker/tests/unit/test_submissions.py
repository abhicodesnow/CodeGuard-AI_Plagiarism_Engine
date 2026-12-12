"""Submissions: which files belong together, and each one's document and fingerprints."""

from __future__ import annotations

from ast_engine import tokenize
from cpp_samples import ALICE, BOB_MAIN, BOB_STATS
from submissions import (
    _FILE_GAP,
    build_submission,
    file_header,
    fingerprint_files,
    group_paths,
)

K, W = 12, 6


class TestGroupPaths:
    def test_top_level_folders_and_files_are_submissions(self) -> None:
        groups = group_paths(["alice/main.cpp", "alice/util.h", "bob/main.cpp", "carol.cpp"])
        assert groups == {
            "alice": {"alice/main.cpp": "main.cpp", "alice/util.h": "util.h"},
            "bob": {"bob/main.cpp": "main.cpp"},
            "carol.cpp": {"carol.cpp": "carol.cpp"},
        }

    def test_folders_every_file_shares_are_not_submissions(self) -> None:
        groups = group_paths([
            "fall/hw3/alice/main.cpp", "fall/hw3/bob/src/main.cpp", "fall/hw3/bob/src/util.h",
        ])
        assert groups == {
            "alice": {"fall/hw3/alice/main.cpp": "main.cpp"},
            "bob": {"fall/hw3/bob/src/main.cpp": "src/main.cpp",
                    "fall/hw3/bob/src/util.h": "src/util.h"},
        }

    def test_a_folder_of_single_files_is_one_submission_per_file(self) -> None:
        groups = group_paths(["hw3/alice.cpp", "hw3/bob.cpp"])
        assert set(groups) == {"alice.cpp", "bob.cpp"}

    def test_files_of_a_zip_inside_the_zip_are_one_submission(self) -> None:
        # The ZIP reader names the files of hw3/dave.zip hw3/dave/...
        groups = group_paths(["hw3/dave/main.cpp", "hw3/dave/lib/list.h", "hw3/erin/main.cpp"])
        assert groups["dave"] == {"hw3/dave/main.cpp": "main.cpp",
                                  "hw3/dave/lib/list.h": "lib/list.h"}

    def test_no_files(self) -> None:
        assert group_paths([]) == {}


def _lines(text: str) -> list[str]:
    return text.split("\n")


class TestBuildSubmission:
    def test_a_single_file_is_its_own_document(self) -> None:
        sub = build_submission("alice", {"main.cpp": ALICE}, k=K, w=W)
        assert sub.files == ["main.cpp"]
        assert sub.document == ALICE
        assert sub.line_count == ALICE.count("\n")
        assert sub.token_count == len(tokenize(ALICE))
        assert len(sub.hashes) == len(sub.positions) == len(sub.start_lines) == len(sub.end_lines)
        assert sub.syntax_error_files == []

    def test_a_document_always_ends_with_a_newline(self) -> None:
        sub = build_submission("x", {"x.cpp": "int main() { return 0; }"}, k=K, w=W)
        assert sub.document == "int main() { return 0; }\n"
        assert sub.line_count == 1

    def test_files_follow_each_other_under_header_lines(self) -> None:
        sub = build_submission("bob", {"stats.h": BOB_STATS, "main.cpp": BOB_MAIN}, k=K, w=W)
        assert sub.files == ["main.cpp", "stats.h"]
        assert sub.document == (
            file_header("main.cpp") + "\n" + BOB_MAIN + "\n"
            + file_header("stats.h") + "\n" + BOB_STATS
        )
        assert file_header("stats.h") == "// ===== stats.h ====="

    def test_fingerprint_lines_point_into_the_document(self) -> None:
        files = {"main.cpp": BOB_MAIN, "stats.h": BOB_STATS}
        sub = build_submission("bob", files, k=K, w=W)
        doc = _lines(sub.document)
        streams = {path: tokenize(source) for path, source in files.items()}
        # Token positions of stats.h come after main.cpp's and a gap
        token_offset = {"main.cpp": 0, "stats.h": len(streams["main.cpp"]) + _FILE_GAP}
        # main.cpp starts on line 2 (after its header); stats.h after main.cpp,
        # a blank line and its header
        first_line = {"main.cpp": 2, "stats.h": 2 + BOB_MAIN.count("\n") + 2}

        for i, position in enumerate(sub.positions):
            path = "main.cpp" if position < token_offset["stats.h"] else "stats.h"
            local = position - token_offset[path]
            stream, source = streams[path], _lines(files[path])
            start, end = sub.start_lines[i], sub.end_lines[i]
            assert first_line[path] <= start <= end
            assert doc[start - 1] == source[stream.lines[local]]
            assert doc[end - 1] == source[stream.lines[local + K - 1]]
        assert len(sub.positions) > 20

    def test_no_kgram_spans_two_files(self) -> None:
        main_only = build_submission("m", {"main.cpp": BOB_MAIN}, k=K, w=W)
        stats_only = build_submission("s", {"stats.h": BOB_STATS}, k=K, w=W)
        both = build_submission("b", {"main.cpp": BOB_MAIN, "stats.h": BOB_STATS}, k=K, w=W)
        assert both.fingerprint_set() == main_only.fingerprint_set() | stats_only.fingerprint_set()
        main_positions = [p for p in both.positions if p < len(tokenize(BOB_MAIN))]
        stats_positions = [p for p in both.positions if p >= len(tokenize(BOB_MAIN))]
        assert min(stats_positions) - max(main_positions) > 100_000

    def test_files_with_syntax_errors_are_listed(self) -> None:
        sub = build_submission("x", {"ok.cpp": ALICE, "broken.cpp": "int main( {"}, k=K, w=W)
        assert sub.syntax_error_files == ["broken.cpp"]
        assert sub.token_count == len(tokenize(ALICE)) + len(tokenize("int main( {"))


PY_ALICE = """\
def average(scores):
    total = 0
    for s in scores:
        total += s
    return total / len(scores)


def best(scores):
    top = scores[0]
    for s in scores:
        if s > top:
            top = s
    return top
"""

PY_BOB = '''\
"""My own work, honest."""


def mean(marks):
    acc = 0  # sum
    for m in marks:
        acc += m
    return acc / len(marks)


def highest(marks):
    best_so_far = marks[0]
    for m in marks:
        if m > best_so_far:
            best_so_far = m
    return best_so_far
'''


class TestLanguages:
    def test_a_python_copy_matches_its_original(self) -> None:
        alice = build_submission("alice", {"stats.py": PY_ALICE}, k=K, w=W)
        bob = build_submission("bob", {"grades.py": PY_BOB}, k=K, w=W)
        assert alice.hashes and alice.fingerprint_set() == bob.fingerprint_set()
        assert 1 <= min(bob.start_lines) and max(bob.end_lines) <= bob.line_count

    def test_python_never_matches_cpp(self) -> None:
        python = build_submission("p", {"stats.py": PY_ALICE}, k=K, w=W)
        cpp = build_submission("c", {"main.cpp": ALICE}, k=K, w=W)
        assert python.hashes and cpp.hashes
        assert not python.fingerprint_set() & cpp.fingerprint_set()

    def test_starter_code_is_read_in_its_own_language(self) -> None:
        sub = build_submission("alice", {"stats.py": PY_ALICE}, k=K, w=W)
        assert fingerprint_files({"starter.py": PY_ALICE}, k=K, w=W) == sub.fingerprint_set()
        assert not fingerprint_files({"starter.cpp": PY_ALICE}, k=K, w=W) & sub.fingerprint_set()


class TestFingerprintFiles:
    def test_the_union_of_every_files_fingerprints(self) -> None:
        files = {"main.cpp": BOB_MAIN, "stats.h": BOB_STATS}
        sub = build_submission("bob", files, k=K, w=W)
        assert fingerprint_files(files, k=K, w=W) == sub.fingerprint_set()
        assert fingerprint_files({}, k=K, w=W) == set()
