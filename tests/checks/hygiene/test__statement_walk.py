"""Mirror of scripts/checks/hygiene/_statement_walk.py, and the cost its callers must keep."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from scripts.checks.ci_guards import validate_ops_portal_patch_targets as patch_targets
from scripts.checks.hygiene import validate_raises_discrimination as raises_discrimination
from scripts.checks.hygiene import validate_test_count_coupling as count_coupling
from scripts.checks.hygiene._statement_walk import child_statements, walk_statements
from tests.fixtures.portal_project import use_project_at

_EVERY_BLOCK = """
import os
@decorate(lambda: 1)
class A(Base):
    x: int = 1
    async def m(self, a=[i for i in range(3)]):
        async with a as b, c:
            await b
        async for i in a:
            pass
        else:
            return
def f():
    try:
        if a: b = 1
        elif c: del d
        else: global e
    except (E, F) as g:
        raise
    else:
        while h: break
        else: continue_ = 1
    finally:
        for i in j: assert i
        else: k += 1
    try: pass
    except* G: pass
    match subject:
        case [1, *rest] if rest:
            with l: import m
        case _:
            def nested(): yield 1
"""
_STATEMENTS = (ast.mod, ast.stmt, ast.ExceptHandler, ast.match_case)


class TestWalkStatements:
    def test_yields_exactly_the_statements_ast_walk_yields_in_its_order(self) -> None:
        tree = ast.parse(_EVERY_BLOCK)
        expected = [node for node in ast.walk(tree) if isinstance(node, _STATEMENTS)]
        assert {ast.match_case, ast.TryStar, ast.AsyncFor, ast.AsyncWith, ast.While} <= {type(node) for node in expected}
        assert list(walk_statements(tree)) == expected

    @pytest.mark.parametrize("source", ["lambda: g", "a if b else c"], ids=["lambda", "conditional"])
    def test_an_expression_body_is_not_a_block(self, source: str) -> None:
        expression = ast.parse(source).body[0].value
        assert isinstance(expression.body, ast.expr)
        assert list(child_statements(expression)) == []

    def test_an_expression_statement_holds_no_statement(self) -> None:
        call = ast.parse("f(lambda: g)").body[0]
        assert list(child_statements(call)) == []


@pytest.fixture
def expanded(monkeypatch: pytest.MonkeyPatch) -> list[ast.AST]:
    """Every node ast.walk or ast.iter_child_nodes opens while the test runs."""
    seen: list[ast.AST] = []
    real = ast.iter_child_nodes

    def spy(node: ast.AST):
        seen.append(node)
        return real(node)

    monkeypatch.setattr(ast, "iter_child_nodes", spy)
    return seen


class TestGateCost:
    def _write(self, root: Path, source: str) -> Path:
        path = root / "tests" / "test_x.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def test_count_coupling_opens_no_expression_without_a_candidate(self, tmp_path: Path, expanded: list[ast.AST]) -> None:
        path = self._write(tmp_path, "def test_x():\n    rows = load(TABLE_NAMES)\n    assert rows == [1, (2, 3)]\n")
        with use_project_at(tmp_path):
            assert count_coupling._scan_file(path) == []
        assert expanded == []

    def test_raises_scan_opens_no_expression_when_raises_is_never_named(self, tmp_path: Path, expanded: list[ast.AST]) -> None:
        path = self._write(tmp_path, "import pytest\n\n\ndef test_x():\n    assert pytest.approx(1) == f(2)\n")
        assert raises_discrimination.scan_file(path, tmp_path) == []
        assert expanded == []

    def test_patch_targets_parses_no_file_that_names_no_moved_caller(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = self._write(tmp_path, "def test_x():\n    assert f(1)\n")
        parsed: list[str] = []
        real = ast.parse
        monkeypatch.setattr(ast, "parse", lambda source, *args, **kw: (parsed.append(source), real(source, *args, **kw))[1])
        with use_project_at(tmp_path):
            assert patch_targets._scan_file(path) == []
        assert parsed == []

    def test_a_non_ascii_spelling_of_a_guarded_name_is_still_found(self, tmp_path: Path) -> None:
        body = (
            "from unittest.mock import patch\n\n\ndef test_x():\n"
            '    with patch("scripts.ops_data_portal.gate_write"):\n        \uff46ile_decision()\n'
        )
        path = self._write(tmp_path, body)
        with use_project_at(tmp_path):
            assert len(patch_targets._scan_file(path)) == 1
        body = "import pytest\n\n\ndef test_x():\n    with pytest.\uff52aises(Exception):\n        f()\n"
        path = self._write(tmp_path, body)
        assert len(raises_discrimination.scan_file(path, tmp_path)) == 1
