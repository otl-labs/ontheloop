"""scripts/checks/sloc/limit.py holds the SLOC limit and imports nothing (rec-6258)."""

from __future__ import annotations

import ast
from pathlib import Path

from scripts.checks.sloc import limit


def test_sloc_limit_is_the_int_500() -> None:
    assert limit.SLOC_LIMIT == 500
    assert isinstance(limit.SLOC_LIMIT, int)


def test_limit_module_imports_nothing() -> None:
    tree = ast.parse(Path(limit.__file__).read_text(encoding="utf-8"))
    assert [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))] == []
