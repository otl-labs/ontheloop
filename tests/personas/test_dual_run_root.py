"""dual_run.run() resolves the project root at call time (rec-5959)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.personas.dual_run import __main__ as dual_run_main
from tests.fixtures.project_root import fixture_project  # noqa: F401


class _Sentinel(Exception):
    pass


def test_run_resolves_root_at_call_time(fixture_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    seen: list[Path] = []

    def fake_make_git(root: Path) -> object:
        seen.append(root)
        raise _Sentinel

    monkeypatch.setattr(dual_run_main, "make_git", fake_make_git)
    with pytest.raises(_Sentinel):
        dual_run_main.run("code_reviewer", "2026-12-01", "2026-12-01", None)
    assert seen == [fixture_project]


def test_module_holds_no_root() -> None:
    text = Path(dual_run_main.__file__).read_text(encoding="utf-8")
    roots, _siblings = root_sites(text)
    assert roots == []
