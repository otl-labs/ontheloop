"""The retired verifier harness stays out of the tree (Decision 344)."""

from __future__ import annotations

import ast
import subprocess

from scripts.checks import _common


def _modules(text: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return found


def test_no_shipped_code_imports_the_harness_from_code_that_stays() -> None:
    listed = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=_common.ROOT, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.split()
    assert listed
    assert not [rel for rel in listed if rel.startswith("scripts/verifiers/")]
    importers = [
        rel
        for rel in listed
        if any(
            name == "scripts.verifiers" or name.startswith("scripts.verifiers.")
            for name in _modules((_common.ROOT / rel).read_text(encoding="utf-8"))
        )
    ]
    assert importers == []
