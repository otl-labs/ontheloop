"""decision_rels() and decision_paths() name the same two files (rec-6022)."""

from __future__ import annotations

from scripts import decisions_md
from scripts.paths import current


def test_decision_rels_names_the_modules_own_files() -> None:
    rels = decisions_md.decision_rels()
    assert rels == ("docs/DECISIONS.md", "docs/DECISIONS_ARCHIVE.md")
    assert [current().project_root / rel for rel in rels] == decisions_md.decision_paths()
