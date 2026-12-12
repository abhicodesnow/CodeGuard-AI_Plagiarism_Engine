"""AST-based token extraction for C/C++ and Python source code using tree-sitter.

A file becomes the sequence of its syntax-tree node types in depth-first order,
each with the line it starts on. Only node *types* are kept: identifiers,
literals and type names all look the same (``identifier``, ``number_literal``,
``primitive_type``), so renaming variables or changing constants does not
change the tokens.

Comments are dropped, so adding, removing or rewording comments does not either.
In Python so are docstrings (and any other statement that is only a string).

Python tokens carry a ``py:`` prefix: the two grammars share node types
(``identifier``, ``(``, ``return``...), and a Python file must never share a
fingerprint with a C/C++ one by chance.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import tree_sitter
import tree_sitter_cpp
import tree_sitter_python

logger = logging.getLogger(__name__)

_PARSERS = {
    "cpp": tree_sitter.Parser(tree_sitter.Language(tree_sitter_cpp.language())),
    "python": tree_sitter.Parser(tree_sitter.Language(tree_sitter_python.language())),
}
_TOKEN_PREFIX = {"cpp": "", "python": "py:"}

# The files CodeGuard compares (minio_client keeps only these) and their language
LANGUAGE_OF_EXTENSION = {
    ".c": "cpp", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".h": "cpp", ".hpp": "cpp",
    ".py": "python",
}


def language_of(path: str) -> str:
    """A file's language, from its extension (C/C++ for one we don't know)."""
    return LANGUAGE_OF_EXTENSION.get(PurePosixPath(path).suffix.lower(), "cpp")


def _is_bare_string(node: tree_sitter.Node) -> bool:
    """A Python statement that is only a string: a docstring, or text kept as a comment."""
    return (
        node.type == "expression_statement"
        and node.named_child_count == 1
        and node.named_children[0].type in ("string", "concatenated_string")
    )

# Node types left out of the token stream.
SKIPPED_NODE_TYPES = frozenset({"comment"})


@dataclass
class TokenStream:
    """The tokens of one file.

    ``types[i]`` is the node type of token *i* and ``lines[i]`` the line it
    starts on (0-based). In depth-first order a node starts no earlier than
    the one before it, so ``lines`` never decreases.
    """

    types: list[str] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)
    had_errors: bool = False      # the parser found syntax errors (those parts are left out)

    def __len__(self) -> int:
        return len(self.types)


def tokenize(source_code: str, language: str = "cpp") -> TokenStream:
    """Parse source code (``language``: ``cpp`` or ``python``, see language_of)
    into a :class:`TokenStream`.

    Syntax errors set ``had_errors`` and never raise. Tokens the parser had
    to invent (a missing ``;``) are left out, and so is each ``ERROR`` node
    itself, but not the code inside it: one unclosed bracket can put the rest
    of the file in an ``ERROR`` node, and that code still counts. The walk is
    iterative, so deeply nested code is fine.

    Raises:
        UnicodeEncodeError: *source_code* holds lone surrogates (not text).
    """
    stream = TokenStream()
    if not source_code:
        return stream

    prefix = _TOKEN_PREFIX[language]
    python = language == "python"
    tree = _PARSERS[language].parse(source_code.encode("utf-8"))
    cursor = tree.walk()
    types, lines = stream.types, stream.lines
    error_nodes = 0

    while True:
        node = cursor.node
        descend = True
        if node.is_missing:
            error_nodes += 1
            descend = False
        elif node.is_error:
            error_nodes += 1          # the node is left out, what is inside it is not
        elif node.type in SKIPPED_NODE_TYPES or (python and _is_bare_string(node)):
            descend = False
        else:
            types.append(prefix + node.type)
            lines.append(node.start_point[0])

        if descend and cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                stream.had_errors = error_nodes > 0
                if error_nodes:
                    logger.debug("%d syntax error node(s)", error_nodes)
                return stream


def extract_tokens(source_code: str, language: str = "cpp") -> list[str]:
    """The node types of :func:`tokenize`, without line numbers."""
    return tokenize(source_code, language).types


def extract_tokens_with_errors(source_code: str, language: str = "cpp") -> tuple[list[str], bool]:
    """``(tokens, had_errors)`` — see :func:`tokenize`."""
    stream = tokenize(source_code, language)
    return stream.types, stream.had_errors
