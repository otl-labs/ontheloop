"""Mirror test of scripts/checks/_testpaths.py (rec-6025)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _testpaths as tp


def _write(root: Path, text: str) -> None:
    (root / "pyproject.toml").write_text(text, encoding="utf-8")


def _paths(entries: str) -> str:
    return f"[tool.pytest.ini_options]\ntestpaths = {entries}\n"


def test_declared_roots_come_from_ini_options_testpaths(tmp_path: Path) -> None:
    (tmp_path / "suite").mkdir()
    (tmp_path / "more" / "tests").mkdir(parents=True)
    _write(tmp_path, _paths('["suite", "./more/tests/"]'))
    result = tp.declared_test_roots(tmp_path)
    assert (result.state, result.roots, result.reason) == ("declared", ("more/tests", "suite"), "")
    assert tp.require_test_roots(tmp_path) == ("more/tests", "suite")


def test_roots_are_normalised_deduplicated_and_collapsed(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    _write(tmp_path, _paths('["a", "a", "a/b", "missing"]'))
    assert tp.declared_test_roots(tmp_path).roots == ("a",)


def test_missing_key_or_file_is_undeclared_with_a_reason(tmp_path: Path) -> None:
    result = tp.declared_test_roots(tmp_path)
    assert result.state == "undeclared"
    assert result.reason
    _write(tmp_path, "[tool.pytest.ini_options]\naddopts = '-q'\n")
    assert tp.declared_test_roots(tmp_path).state == "undeclared"
    _write(tmp_path, "[tool.pytest]\ntestpaths = ['tests']\n")
    native = tp.declared_test_roots(tmp_path)
    assert native.state == "undeclared"
    assert "native" in native.reason
    _write(tmp_path, '[project]\nname = "x"\n')
    result = tp.declared_test_roots(tmp_path)
    assert result.state == "undeclared"
    assert "testpaths" in result.reason
    with pytest.raises(tp.TestRootsError):
        tp.require_test_roots(tmp_path)


@pytest.mark.parametrize(
    "entries",
    [
        "[]",
        '["/abs"]',
        '["../x"]',
        '["t*"]',
        '[""]',
        '["."]',
        "[3]",
        '"tests"',
        '["nothere"]',
        '["a\\\\b"]',
        '["x/../tests"]',
        '["tests/./unit"]',
        '["tests//unit"]',
        '["././"]',
    ],
)
def test_bad_entries_are_invalid_with_a_reason(tmp_path: Path, entries: str) -> None:
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    _write(tmp_path, _paths(entries))
    result = tp.declared_test_roots(tmp_path)
    assert result.state == "invalid"
    assert result.reason
    assert result.roots == ()


def test_bad_entries_also_cover_symlinks_tables_and_unreadable_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    _write(tmp_path, _paths('["link"]'))
    assert tp.declared_test_roots(tmp_path).state == "invalid"
    outside = tmp_path / "outside"
    outside.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    (project / "escape").symlink_to(outside)
    _write(project, _paths('["escape"]'))
    assert tp.declared_test_roots(project).state == "invalid"
    _write(tmp_path, "tool = 3\n")
    assert tp.declared_test_roots(tmp_path).state == "invalid"
    _write(tmp_path, "[tool]\npytest = 3\n")
    assert tp.declared_test_roots(tmp_path).state == "invalid"
    _write(tmp_path, "[tool.pytest]\nini_options = 3\n")
    assert tp.declared_test_roots(tmp_path).state == "invalid"
    (tmp_path / "pyproject.toml").unlink()
    (tmp_path / "pyproject.toml").mkdir()
    assert tp.declared_test_roots(tmp_path).state == "invalid"
    (tmp_path / "pyproject.toml").rmdir()
    _write(tmp_path, _paths('["real"]'))

    def denied(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", denied)
    result = tp.declared_test_roots(tmp_path)
    assert result.state == "invalid"
    assert "cannot be read" in result.reason


@pytest.mark.parametrize("name", ["pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini"])
def test_a_higher_precedence_pytest_config_is_invalid(tmp_path: Path, name: str) -> None:
    (tmp_path / "tests").mkdir()
    _write(tmp_path, _paths('["tests"]'))
    assert tp.declared_test_roots(tmp_path).state == "declared"
    (tmp_path / name).write_text("", encoding="utf-8")
    result = tp.declared_test_roots(tmp_path)
    assert result.state == "invalid"
    assert name in result.reason


def test_a_native_pytest_table_beside_ini_options_is_invalid(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    _write(tmp_path, '[tool.pytest]\nstrict = true\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    assert tp.declared_test_roots(tmp_path).state == "invalid"


def test_unparseable_pyproject_is_invalid_and_never_raises(tmp_path: Path) -> None:
    _write(tmp_path, "this is [[ not toml")
    result = tp.declared_test_roots(tmp_path)
    assert result.state == "invalid"
    assert "does not parse" in result.reason
    assert tp.roots_from_pyproject_text("= nope", tmp_path).state == "invalid"
