"""Mirror tests for scripts/settings/current_homes.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.settings.current_homes import current_home, load_current_homes, read_current_homes
from scripts.settings.schema import SettingsError


def _file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "homes.yaml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("current_homes: [unclosed\n", "homes.yaml: cannot parse"),
        ("current_homes: {a: null, a: null}\n", "homes.yaml: cannot parse"),
        ("- a\n", "must hold exactly one key"),
        ("current_homes: {}\n", "a non-empty mapping"),
        ("current_homes: {a: null}\nother: 1\n", "must hold exactly one key"),
        ("current_homes: {a: somewhere}\n", "current_homes.a must be null or a mapping"),
        ("current_homes: {1: null}\n", "current_homes.1 must be null or a mapping keyed by a setting id"),
    ],
)
def test_a_bad_file_raises(tmp_path: Path, text: str, needle: str) -> None:
    with pytest.raises(SettingsError, match="homes.yaml") as caught:
        read_current_homes(_file(tmp_path, text))
    assert needle in str(caught.value)


def test_a_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="cannot be read"):
        read_current_homes(tmp_path / "homes.yaml")


def test_null_and_an_entry_are_both_kept(tmp_path: Path) -> None:
    got = read_current_homes(_file(tmp_path, "current_homes: {a: null, b: {current_home: x}}\n"))
    assert got == {"a": None, "b": {"current_home": "x"}}


def test_current_home_names_a_home_or_raises() -> None:
    homes = load_current_homes()
    held = {i: e["current_home"] for i, e in homes.items() if e and e["current_home"]}
    assert held and {i: current_home(i) for i in held} == held
    for row_id in ("no.such.setting", next(i for i, e in homes.items() if e is None)):
        with pytest.raises(SettingsError, match="names no current home"):
            current_home(row_id)
