"""The one pass gives ast.walk's nodes in ast.walk's order, each with its parent."""

from __future__ import annotations

import ast

from scripts.checks._syntax_nodes import nodes_and_parents

_SOURCE = '''
import a.b as c

@d(1, *e, k=[f for g in h if g])
async def outer(x: int = 1, *y, **z):
    """Words."""
    def inner():
        return {**x, "k": lambda q: q or 2}
    with open(x) as m, n:
        try:
            pass
        except* (ValueError, TypeError) as error:
            raise
    match x:
        case {"k": [1, *rest], **more}:
            return f"{x!r:>{y}}"
'''


def test_the_nodes_are_ast_walks_in_its_order() -> None:
    tree = ast.parse(_SOURCE)
    nodes, _ = nodes_and_parents(tree)
    assert [id(node) for node in nodes] == [id(node) for node in ast.walk(tree)]


def test_each_node_names_its_parent_and_the_root_itself() -> None:
    nodes, parents = nodes_and_parents(ast.parse(_SOURCE))
    assert parents[0] == 0 and len(parents) == len(nodes) > 60
    for index, parent in list(enumerate(parents))[1:]:
        assert any(child is nodes[index] for child in ast.iter_child_nodes(nodes[parent]))
