"""scripts/checks/sloc/_shared.py: the limit read from limit.py and the gated-file scan (rec-6258)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _common
from scripts.checks.sloc import _shared, limit


def test_sloc_limit_is_read_from_limit_module() -> None:
    assert _shared._SLOC_LIMIT is limit.SLOC_LIMIT


def test_iter_gated_py_files_sorts_skips_and_prunes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for rel in ("b.py", "a.py", "pkg/__init__.py", "pkg/c.py", "notes.txt", ".venv/x.py", "docker/y.py"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    found = [p.relative_to(tmp_path).as_posix() for p in _shared.iter_gated_py_files()]
    assert found == ["a.py", "b.py", "pkg/c.py"]
