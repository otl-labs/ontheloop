"""Rule 4 of map_source_to_test accepts a mirror the plan will create (rec-6450)."""

from pathlib import Path

import pytest

from tests.fixtures.coverage_checker_module import checker
from tests.fixtures.declared_testpaths import declare_source_roots


@pytest.fixture(autouse=True)
def _declared_source_roots(tmp_path: Path) -> None:
    declare_source_roots(tmp_path)


_SOURCE = "src/lambdas/zz_fixture/search.py"
_FLAT = "tests/test_zz_fixture_handler.py"
_MIRROR = "tests/lambdas/zz_fixture/test_search.py"


def _repo(root: Path, *, flat: bool = False) -> frozenset[Path]:
    (root / _SOURCE).parent.mkdir(parents=True)
    (root / _SOURCE).write_text("X = 1\n", encoding="utf-8")
    if flat:
        (root / _FLAT).parent.mkdir(parents=True, exist_ok=True)
        (root / _FLAT).write_text("", encoding="utf-8")
    return frozenset({(root / _MIRROR).resolve()})


def test_flat_fallback_accepts_a_planned_mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    planned = _repo(tmp_path)
    monkeypatch.setattr(checker, "ROOT", tmp_path.resolve())
    source = tmp_path.resolve() / _SOURCE
    assert checker.map_source_to_test(source, planned=planned) == tmp_path.resolve() / _MIRROR
    assert checker.map_source_to_test(source) == tmp_path.resolve() / _FLAT


def test_planned_mirror_ignored_when_the_flat_home_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    planned = _repo(tmp_path, flat=True)
    monkeypatch.setattr(checker, "ROOT", tmp_path.resolve())
    source = tmp_path.resolve() / _SOURCE
    assert checker.map_source_to_test(source, planned=planned) == tmp_path.resolve() / _FLAT
