"""AST-based token extraction for C/C++ source code using tree-sitter.

A file becomes the sequence of its syntax-tree node types in depth-first order,
each with the line it starts on. Only node *types* are kept: identifiers,
literals and type names all look the same (``identifier``, ``number_literal``,
``primitive_type``), so renaming variables or changing constants does not
change the tokens.

Comments are dropped, so adding, removing or rewording comments does not either.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import tree_sitter
import tree_sitter_cpp

logger = logging.getLogger(__name__)

_CPP_LANGUAGE = tree_sitter.Language(tree_sitter_cpp.language())
_PARSER = tree_sitter.Parser(_CPP_LANGUAGE)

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


def tokenize(source_code: str) -> TokenStream:
    """Parse C/C++ source into a :class:`TokenStream`.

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

    tree = _PARSER.parse(source_code.encode("utf-8"))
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
        elif node.type in SKIPPED_NODE_TYPES:
            descend = False
        else:
            types.append(node.type)
            lines.append(node.start_point[0])

        if descend and cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                stream.had_errors = error_nodes > 0
                if error_nodes:
                    logger.debug("%d syntax error node(s)", error_nodes)
                return stream


def extract_tokens(source_code: str) -> list[str]:
    """The node types of :func:`tokenize`, without line numbers."""
    return tokenize(source_code).types


def extract_tokens_with_errors(source_code: str) -> tuple[list[str], bool]:
    """``(tokens, had_errors)`` — see :func:`tokenize`."""
    stream = tokenize(source_code)
    return stream.types, stream.had_errors
