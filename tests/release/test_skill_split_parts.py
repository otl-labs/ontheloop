"""The skills split into shipped method and this repository's guidance, one test per part (rec-5591)."""

from __future__ import annotations

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.release import shipped_prose


def _ships_clean(guidance: str, *files: str) -> None:
    """Each file has a shipping row, names nothing of this repository's own, and tells its reader of the guidance."""
    table = release_table.load()
    for path in files:
        row = table.resolve(path)
        assert row is not None and row.bucket == "release_schema_defaults", path
        assert guidance in (_common.ROOT / path).read_text(encoding="utf-8"), path
    assert (_common.ROOT / guidance).is_file()
    assert shipped_prose.unshippable_prose(table, [*release_table.tracked_paths(), *files]) == []


def test_orient_skill_and_command_ship_clean() -> None:
    guidance = "ontheloop/guidance/skills/orient.md"
    command = ".claude/commands/orient.md"
    _ships_clean(guidance, ".claude/skills/orient/SKILL.md", command)
    said = (_common.ROOT / command).read_text(encoding="utf-8")
    assert said.index(guidance) < said.index("## Step 1"), "Step 2 needs what the guidance holds"
