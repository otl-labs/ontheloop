"""scripts.paths, the path resolver's old name, is ontheloop.paths itself and warns (Decision 292 cl.5, rec-7811)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_SAME = """
import importlib
import warnings
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    import scripts.paths.roles as old_roles
import ontheloop.paths as new
from scripts import paths as old
from scripts.paths import CONTRACTS_REL, role
from scripts.paths.at_ref import FORMER
from scripts.paths.contracts import CONTRACTS_REL as from_contracts
from scripts.paths.roles import CONTRACTS_REL as from_roles
assert old is new and old_roles is new.roles and role is new.role and FORMER is new.at_ref.FORMER
assert from_contracts == from_roles == CONTRACTS_REL == new.CONTRACTS_REL
for name in ("at_ref", "contracts", "roles", "roots"):
    assert importlib.import_module(f"scripts.paths.{name}") is importlib.import_module(f"ontheloop.paths.{name}")
print([str(w.message) for w in caught if w.category is DeprecationWarning])
"""


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8", check=False)


def test_the_old_name_is_the_same_modules_and_warns_once() -> None:
    out = _run("-c", _SAME)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "['scripts.paths is now ontheloop.paths']"
