"""Live-tree tests of _population.check_module_index (rec-6136); tmp-tree cases live in test__population.py."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import scripts.checks.hygiene.validate_placement  # noqa: F401  -- registers "validate_placement" regardless of run order
from scripts.checks import registry
from scripts.checks.contracts import _population

_ROOT = Path(__file__).resolve().parents[3]


class TestCheckModuleIndex:
    def test_index_matches_one_pass_reference_on_live_tree(self) -> None:
        names = set(registry.all_checks())
        reference: dict[str, Path] = {}
        for py_path in sorted((_ROOT / "scripts" / "checks").rglob("*.py")):
            try:
                tree = ast.parse(py_path.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for deco in node.decorator_list:
                        if isinstance(deco, ast.Call):
                            for name in names - reference.keys():
                                if _population._call_registers_name(deco, name):
                                    reference[name] = py_path
        index = _population.check_module_index(_ROOT)
        assert {n: p for n, p in index.items() if n in names} == reference
        assert len(reference) >= 100
        for name in ("validate_placement", sorted(reference)[0]):
            assert _population._find_check_module(name, _ROOT) == index.get(name)

    def test_each_module_parsed_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: list[Path] = []
        real = _population._module_source_and_tree

        def spy(path: Path):  # noqa: ANN202
            seen.append(path)
            return real(path)

        monkeypatch.setattr(_population, "_module_source_and_tree", spy)
        _population.check_module_index(_ROOT)
        assert len(seen) == len(set(seen)) == len(list((_ROOT / "scripts" / "checks").rglob("*.py")))
