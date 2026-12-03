"""The dual-run calibration package is repository_only and no shipping module imports it (rec-5959)."""

from __future__ import annotations

import ast
from pathlib import Path

from scripts.checks.contracts import release_table
from scripts.checks.hygiene import _repo_paths

PACKAGE = "scripts.personas.dual_run"
PACKAGE_DIR = "scripts/personas/dual_run/"
REPO = Path(__file__).resolve().parents[3]


def _tracked_py() -> list[str]:
    return [p for p in release_table.tracked_paths(REPO) if p.endswith(".py") and (REPO / p).is_file()]


def test_dual_run_package_is_repository_only() -> None:
    table = release_table.load()
    package = [p for p in _tracked_py() if p.startswith(PACKAGE_DIR)]
    assert package
    for path in package:
        row = table.resolve(path)
        assert row is not None and row.kind == "bucket" and row.bucket == "repository_only", path
    outside = [p for p in _tracked_py() if p.startswith("scripts/personas/") and not p.startswith(PACKAGE_DIR)]
    assert any(_repo_paths._shipping_module(table, p) for p in outside)


def _names_dual_run(path: str, tree: ast.AST) -> bool:
    in_personas = path.startswith("scripts/personas/") and path.count("/") == 2
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name == PACKAGE or a.name.startswith(PACKAGE + ".") for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level == 0:
                if mod == PACKAGE or mod.startswith(PACKAGE + "."):
                    return True
                if mod == "scripts.personas" and any(a.name == "dual_run" for a in node.names):
                    return True
            elif in_personas:
                if mod == "dual_run" or mod.startswith("dual_run."):
                    return True
                if mod == "" and any(a.name == "dual_run" for a in node.names):
                    return True
    return False


def test_no_shipping_module_imports_dual_run() -> None:
    table = release_table.load()
    offenders = []
    for path in _tracked_py():
        if not any(path.startswith(t + "/") for t in _repo_paths.TREES) or not _repo_paths._shipping_module(table, path):
            continue
        tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
        if _names_dual_run(path, tree):
            offenders.append(path)
    assert not offenders, offenders
