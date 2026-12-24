"""Statement-only counterparts of ast.iter_child_nodes and ast.walk, the one home for any check that looks for statements.

An exception handler and a match case count as statements here, so their bodies are walked too. No expression holds a
statement, so skipping expression fields loses none, and a whole test tree costs a fraction of ast.walk. Order matches
ast's, so a caller's findings keep theirs.
"""

from __future__ import annotations

import ast
from collections import deque
from collections.abc import Iterator

_BLOCK_FIELDS = frozenset({"body", "orelse", "finalbody", "handlers", "cases"})


def child_statements(node: ast.AST) -> Iterator[ast.AST]:
    """The statements directly under `node`, plus its exception handlers and match cases, in field order."""
    for name in node._fields:
        if name in _BLOCK_FIELDS:
            block = getattr(node, name)
            if isinstance(block, list):
                yield from block


def walk_statements(node: ast.AST) -> Iterator[ast.AST]:
    """`node`, then every statement, exception handler and match case below it, in ast.walk's order."""
    todo = deque([node])
    while todo:
        current = todo.popleft()
        yield current
        todo.extend(child_statements(current))
