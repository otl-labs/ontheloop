"""Skills, commands and agent files that ship name nothing of this repository's own (rec-7850)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.release import shipped_prose

GUIDANCE = "ontheloop/guidance/skills/"
SKILL = ".claude/skills/demo/SKILL.md"
COMMAND = ".claude/commands/demo.md"
AGENT = ".claude/agents/demo.md"
SHIPS = "release_schema_defaults"


def _table(rows: dict[str, object]) -> release_table.Table:
    real = release_table.load()
    files = {path: release_table._row(path, value) for path, value in rows.items()}
    return release_table.Table(real.data, dict(real.directories), {**real.files, **files}, real.exact_only)


def _findings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str, *tracked: str) -> list[str]:
    target = tmp_path / SKILL
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    monkeypatch.setattr(shipped_prose, "_project_root", lambda paths: tmp_path)
    return shipped_prose.unshippable_prose(_table({SKILL: SHIPS}), [SKILL, *tracked])


def test_no_shipping_skill_or_command_names_anything_of_this_repository() -> None:
    table = release_table.load()
    listed = release_table.tracked_paths()
    assert shipped_prose.unshippable_prose(table, listed) == []


@pytest.mark.parametrize(
    "said",
    [
        "see rec-12",
        "follow PLAN-some-thing",
        "roadmap item T4.40",
        "candidate CD.22",
        "slice 2 of it",
        "in this repository",
        "in this repo",
        "the agent_platform profile",
        "read docs/contracts/git-ops.yaml",
        "run bin/venv-python -m scripts.checks.misc.validate_persona_verdict_egress",
        "run validate_persona_verdict_egress",
        "read scripts/checks/misc/validate_persona_verdict_egress.py",
        "read docs/runbooks/demo.md",
        "(Decision 127)",
        "per dec-127",
    ],
)
def test_each_kind_of_own_name_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, said: str) -> None:
    found = _findings(monkeypatch, tmp_path, f"# Demo\n\nFirst.\n\n{said}\n", "docs/runbooks/demo.md")
    assert found and all(item.startswith(f"{SKILL}:5 ") for item in found), found


@pytest.mark.parametrize(
    "said",
    [
        "run bin/venv-python -m scripts.session.preflight",
        "write docs/audit-prompts/AUDIT-{slug}.md",
        "read docs/PROJECT_CONTEXT.md in full",
        "read ontheloop/guidance/skills/demo.md",
        "under audits/",
        "read other/docs/runbooks/demo.md",
    ],
)
def test_what_ships_or_names_no_file_passes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, said: str) -> None:
    assert _findings(monkeypatch, tmp_path, said, "docs/runbooks/demo.md", "docs/PROJECT_CONTEXT.md") == []


def test_a_file_that_cannot_be_read_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(shipped_prose, "_project_root", lambda paths: tmp_path)
    found = shipped_prose.unshippable_prose(_table({COMMAND: SHIPS}), [COMMAND])
    assert len(found) == 1 and found[0].startswith(f"{COMMAND}: cannot be read")


def test_an_agent_file_is_judged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / AGENT
    target.parent.mkdir(parents=True)
    target.write_text("# Demo\n\nNothing in docs/contracts/public-identity.yaml of this repository.\n", encoding="utf-8")
    monkeypatch.setattr(shipped_prose, "_project_root", lambda paths: tmp_path)
    found = shipped_prose.unshippable_prose(_table({AGENT: SHIPS}), [AGENT])
    assert found and all(item.startswith(f"{AGENT}:3 ") for item in found), found
    assert any("public-identity.yaml" in item for item in found), found


def test_a_split_skill_is_not_judged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(shipped_prose, "_project_root", lambda paths: tmp_path)
    split = _table({SKILL: {"split": [SHIPS, "repository_only"], "rec": "rec-5591"}})
    assert shipped_prose.unshippable_prose(split, [SKILL]) == []


def test_every_guidance_file_has_a_shipping_skill_that_names_it() -> None:
    table = release_table.load()
    root = _common.ROOT
    listed = release_table.tracked_paths()
    files = [path for path in listed if path.startswith(GUIDANCE)]
    assert files
    for path in files:
        skill = f".claude/skills/{Path(path).stem}/SKILL.md"
        row = table.resolve(skill)
        assert row is not None and row.bucket == SHIPS, skill
        assert path in (root / skill).read_text(encoding="utf-8")
    for path in listed:
        if path.startswith((".claude/skills/", ".claude/commands/")) and path.endswith(".md"):
            text = (root / path).read_text(encoding="utf-8")
            for named in shipped_prose.GUIDANCE_NAMED.findall(text):
                assert (root / named).is_file(), f"{path} names {named}"
