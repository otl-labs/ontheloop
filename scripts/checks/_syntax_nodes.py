"""One pass over a syntax tree, for checks that would otherwise walk the same tree several times."""

from __future__ import annotations

import ast


def nodes_and_parents(tree: ast.AST) -> tuple[list[ast.AST], list[int]]:
    """Every node in ast.walk's order, and for each the position of its parent (the root names itself)."""
    nodes = [tree]
    parents = [0]
    for index, node in enumerate(nodes):
        for field in node._fields:
            value = getattr(node, field, None)
            if isinstance(value, ast.AST):
                nodes.append(value)
                parents.append(index)
            elif isinstance(value, list):
                children = [item for item in value if isinstance(item, ast.AST)]
                nodes += children
                parents += [index] * len(children)
    return nodes, parents
