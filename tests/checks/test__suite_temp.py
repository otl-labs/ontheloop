"""The big test run keeps its temporary files where no later, smaller pytest run deletes them (rec-8226)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from scripts.checks._suite_temp import suite_temp_root

_ENV = "PYTEST_DEBUG_TEMPROOT"


@pytest.fixture(autouse=True)
def _own_temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_ENV, raising=False)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def _pytest_runs(folder: Path, times: int) -> None:
    module = folder / "test_one.py"
    module.write_text("def test_one(tmp_path):\n    (tmp_path / 'x').write_text('x')\n", encoding="utf-8")
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(folder), str(module)]
    for _ in range(times):
        subprocess.run(cmd, check=True, capture_output=True, cwd=folder)


def test_later_small_runs_leave_the_suites_files(tmp_path: Path) -> None:
    with suite_temp_root():
        _pytest_runs(tmp_path, 1)
        kept = list(Path(os.environ[_ENV]).glob("pytest-of-*/pytest-0/*/x"))
    _pytest_runs(tmp_path, 4)
    assert kept and all(path.is_file() for path in kept)


def test_later_big_runs_still_clear_old_ones(tmp_path: Path) -> None:
    with suite_temp_root():
        _pytest_runs(tmp_path, 4)
        root = Path(os.environ[_ENV])
    assert not list(root.glob("pytest-of-*/pytest-0"))
    assert list(root.glob("pytest-of-*/pytest-3"))


def test_a_root_the_caller_set_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_ENV, "/already/set")
    with suite_temp_root():
        assert os.environ[_ENV] == "/already/set"
    assert os.environ[_ENV] == "/already/set"


def test_the_root_is_gone_after_a_failure_inside(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="^inside$"), suite_temp_root():
        assert Path(os.environ[_ENV]).parent == tmp_path
        raise RuntimeError("inside")
    assert _ENV not in os.environ
