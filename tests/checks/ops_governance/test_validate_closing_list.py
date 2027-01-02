"""A pull request that touches the closing-list folder adds one well-formed list and nothing else."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _common
from scripts.checks.ops_governance import validate_closing_list as check
from scripts.closing_list import document

REL = f"{document.folder()}2027-01-04.yaml"
ROW = {"id": "rec-10", "claim": "done", "priority": "Low", "title": "Tidy", "file": "", "context": "Untidy.", "acceptance": ""}


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    (tmp_path / REL).parent.mkdir(parents=True)
    (tmp_path / REL).write_text(document.dump("2027-01-04", [ROW]), encoding="utf-8")
    return tmp_path


def test_one_new_list_alone_passes(root: Path) -> None:
    assert check.problems([("A", REL)]) == [] == check.problems([("??", REL)])
    assert check.problems([("M", "scripts/x.py")]) == []


@pytest.mark.parametrize(
    ("rows", "said"),
    [
        ([("A", REL), ("M", "scripts/x.py")], "travels alone, but the pull request also changes scripts/x.py"),
        ([("A", REL), ("A", f"{document.folder()}2027-01-11.yaml")], "2 closing-list paths"),
        ([("M", REL)], "a list on main never changes"),
        ([("D", REL)], "a list on main never changes"),
        ([("A", f"{document.folder()}notes.md")], "not a <date>.yaml"),
        ([("A", f"{document.folder()}deep/2027-01-04.yaml")], "not a <date>.yaml"),
        ([("A", f"{document.folder()}2027-01-18.yaml")], "No such file"),
    ],
)
def test_anything_else_is_refused(root: Path, rows: list[tuple[str, str]], said: str) -> None:
    assert any(said in line for line in check.problems(rows)), check.problems(rows)


def test_a_malformed_list_is_refused(root: Path) -> None:
    (root / REL).write_text(document.dump("2027-01-04", [{**ROW, "priority": "Critical"}]), encoding="utf-8")
    assert "priority Critical" in check.problems([("A", REL)])[0]
    private = {**ROW, "context": "Account " + "1234" + "56789012" + " owns it."}
    (root / REL).write_text(document.dump("2027-01-04", [private]), encoding="utf-8")
    assert check.problems([("A", REL)]) == [f"{REL}: rec-10: its text holds a value that may not be public"]


def test_a_list_is_a_file_of_its_own(root: Path) -> None:
    (root / REL).rename(root / "elsewhere.yaml")
    (root / REL).symlink_to(root / "elsewhere.yaml")
    assert check.problems([("A", REL)]) == [f"{REL}: a list is a file of its own, not a link"]


def test_a_path_git_quotes_is_still_in_the_folder(root: Path) -> None:
    quoted = f'"{document.folder()}2027-01-04\\303\\251.yaml"'
    assert "not a <date>.yaml" in check.problems([("A", quoted)])[0]


def test_a_push_may_hold_several_merges(root: Path) -> None:
    rows = [("A", REL), ("M", "scripts/x.py")]
    assert check.problems(rows, one_change=False) == []
    assert check.problems([("M", REL)], one_change=False)


@pytest.mark.parametrize(("pushed", "fails"), [(None, True), ("abc", False)])
def test_the_check_reads_the_diff(root: Path, monkeypatch: pytest.MonkeyPatch, pushed: str | None, fails: bool) -> None:
    monkeypatch.setattr(_common, "get_status_aware_diff", lambda: [("A", REL), ("M", "scripts/x.py")])
    monkeypatch.setattr(_common, "push_context_base", lambda: pushed)
    failed: list[str] = []
    check.validate_closing_list(failed)
    assert bool(failed) is fails
