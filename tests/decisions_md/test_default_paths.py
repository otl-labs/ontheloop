"""The reader's default files come from the active project's path roles, never from this module's own location (rec-6816)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import decisions_md
from scripts.paths import ProjectRootNotFound
from tests.fixtures.project_root import fixture_project  # noqa: F401

_LIVE = "## Decision 9001: Live (Decided)\n\n**Decision:** x.\n"
_ARCHIVE = "## Decision 9002: Archived (Decided)\n\n**Decision:** y.\n"


def _write(root: Path) -> None:
    for rel, text in zip(decisions_md.decision_rels(), (_LIVE, _ARCHIVE), strict=True):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_reader_default_paths_follow_the_project_not_the_module_file(fixture_project: Path) -> None:  # noqa: F811
    _write(fixture_project)
    assert decisions_md.decision_paths() == [fixture_project / rel for rel in decisions_md.decision_rels()]
    assert [r["decision_id"] for r in decisions_md.parse_decisions_md()] == [9001, 9002]
    assert decisions_md.decision_header_numbers() == {9001, 9002}


def test_no_project_raises_instead_of_reading_an_empty_corpus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ProjectRootNotFound):
        decisions_md.parse_decisions_md()
    with pytest.raises(ProjectRootNotFound):
        decisions_md.decision_header_numbers()
