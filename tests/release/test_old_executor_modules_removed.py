"""The checkpoint store and the settings loader of the retired local executor are gone, and nothing that runs names them."""

from __future__ import annotations

import subprocess

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary

MODULES = ("scripts.execution_state", "src.common.config")
FILES = tuple(f"{module.replace('.', '/')}.py" for module in MODULES)
FOLDERS = ("scripts", "src", "bin", ".claude", ".github")


def test_no_shipped_code_imports_a_module_of_the_old_executor() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert sorted(edge for edge in side.edges if edge[1] in MODULES) == []
    assert [path for path in FILES if (_common.ROOT / path).exists()] == []


def test_nothing_that_runs_names_a_removed_module() -> None:
    names = [*MODULES, *FILES, "clear_checkpoint", ".execution-state.json", "THESEUS_CONFIG"]
    command = ["git", "grep", "-lF", *(part for name in names for part in ("-e", name)), "--", *FOLDERS]
    found = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT)
    assert (found.returncode, found.stdout) == (1, "")
