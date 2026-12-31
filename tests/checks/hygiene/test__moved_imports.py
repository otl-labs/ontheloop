"""The import ban: a changed file may not gain a use of a moved module's old name (Decision 292 cl.5, rec-7811)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks.hygiene import _moved_imports as mod

_OLD = "scripts.gone"
_MOVE = mod.Move("scripts/gone", "ontheloop.gone", "2030-01-01", "test_gone_alias.py")


@pytest.fixture(autouse=True)
def _one_move(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "MOVES", (_MOVE,))


@pytest.mark.parametrize(
    ("text", "count"),
    [
        (f"import {_OLD}\n", 1),
        (f"import {_OLD}.sub as s\n", 1),
        (f"from {_OLD} import a, b\n", 1),
        (f"def f():\n    from {_OLD}.sub import a\n", 1),
        ("from scripts import other, gone\n", 1),
        (f"import_module('{_OLD}')\npatch('{_OLD}.sub.name')\n", 2),
        ("from scripts import other\nimport scripts.gone_too\nfrom ontheloop import gone\n", 0),
        (f'"""{_OLD} in prose."""\nX = "{_OLD} moved"\n', 0),
        ("from . import gone\n", 0),
        ("X = 1\n", 0),
        (f"\ufeffimport {_OLD}\n", 1),
        ("import scripts.\uff47one\n", 1),
        ("patch('scripts.g\\x6fne')\n", 1),
    ],
)
def test_what_counts_as_a_use(text: str, count: int) -> None:
    assert len(mod.sites(text)) == count


def test_names_lists_the_old_names_of_a_new_one() -> None:
    assert mod.names("ontheloop.gone") == ("ontheloop.gone", _OLD) and mod.names("ontheloop.x") == ("ontheloop.x",)


def _check(tmp_path: Path, rel: str, head: str | None, base: str | None, old: str | None = "same") -> list[str]:
    if head is not None:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(head, encoding="utf-8")
    failed: list[str] = []
    mod.check_moved_imports(tmp_path, [(rel if old == "same" else old, rel)], {"old.py": base, rel: base}.get, failed)
    return failed


def test_a_file_may_keep_or_lose_a_use_and_never_gain_one(tmp_path: Path) -> None:
    one, two = f"import {_OLD}\n", f"import {_OLD}\nfrom {_OLD} import a\n"
    assert _check(tmp_path, "scripts/a.py", one, one) == [] == _check(tmp_path, "scripts/a.py", one, two)
    (finding,) = _check(tmp_path, "scripts/a.py", two, one)
    assert "rose from 1 to 2 (lines 1, 2); scripts.gone is now ontheloop.gone" in finding
    assert finding.endswith("move_imports scripts/a.py")
    assert _check(tmp_path, "tests/new.py", one, None, None) and _check(tmp_path, "tests/new.py", one, "def broken(:\n")
    assert _check(tmp_path, "tests/renamed.py", one, one, "old.py") == []
    assert _check(tmp_path, "scripts/b.py", "from scripts import gone\n", "X = 1\n")


def test_files_with_nothing_to_judge_are_left_out(tmp_path: Path) -> None:
    assert _check(tmp_path, "scripts/deleted.py", None, f"import {_OLD}\n") == []
    assert _check(tmp_path, "scripts/broken.py", f"import {_OLD}\ndef broken(:\n", None) == []
    assert _check(tmp_path, f"tests/{_MOVE.alias_test}", f"import {_OLD}\n", None) == []
    failed: list[str] = []
    mod.check_moved_imports(tmp_path, [("scripts/a.py", None)], {}.get, failed)
    assert failed == []
