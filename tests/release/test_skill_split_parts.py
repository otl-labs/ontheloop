"""Each part of the skills split (rec-5591): what a split skill still says, and that it could ship."""

from __future__ import annotations

import re

import yaml

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.release import shipped_prose

SHIPS = "release_schema_defaults"
CODE_REVIEW = ".claude/skills/code-review/SKILL.md"
CODE_REVIEWER = "docs/contracts/personas/code_reviewer.yaml"
PLAN_CRITIQUE = ".claude/skills/plan-critique/SKILL.md"
PLAN_CRITIC = "docs/contracts/personas/plan_critic.yaml"


def _text(path: str) -> str:
    return (_common.ROOT / path).read_text(encoding="utf-8")


def _findings_if_shipped(path: str) -> list[str]:
    real = release_table.load()
    files = {**real.files, path: release_table._row(path, SHIPS)}
    table = release_table.Table(real.data, dict(real.directories), files, real.exact_only)
    return shipped_prose.unshippable_prose(table, release_table.tracked_paths())


def _ships_clean(guidance: str, *files: str) -> None:
    """Each file has a shipping row, names nothing of this repository's own, and tells its reader of the guidance."""
    table = release_table.load()
    for path in files:
        row = table.resolve(path)
        assert row is not None and row.bucket == SHIPS, path
        assert guidance in _text(path), path
    assert (_common.ROOT / guidance).is_file()
    assert shipped_prose.unshippable_prose(table, [*release_table.tracked_paths(), *files]) == []


def test_orient_skill_and_command_ship_clean() -> None:
    guidance = "ontheloop/guidance/skills/orient.md"
    command = ".claude/commands/orient.md"
    _ships_clean(guidance, ".claude/skills/orient/SKILL.md", command)
    said = _text(command)
    assert said.index(guidance) < said.index("## Step 1"), "Step 2 needs what the guidance holds"


def _applies_the_prompt(skill_path: str, contract_path: str) -> None:
    """The skill names the prompt as its task, read at main, and copies none of its lines but the verdict rule."""
    skill = _text(skill_path)
    contract = yaml.safe_load(_text(contract_path))
    assert f"git show origin/main:{contract_path}" in skill
    assert "Its task is the prompt_template of" in skill
    assert not re.search(r"^#+ (Step )?[0-9]+[a-z]?[.:]|^[0-9]+[a-z]?(-[0-9]+)?\. |\[(step|dimension) ", skill, re.MULTILINE)
    copied = {" ".join(line.split()) for line in contract["prompt_template"].splitlines() if len(line.split()) > 6}
    allowed = contract["skill_tether"]["verdict_rule"].removeprefix("Deterministic rule: ")
    assert [line for line in copied if line in " ".join(skill.split()) and allowed not in line] == []


def _names_every_input(skill_path: str, contract_path: str) -> None:
    skill = _text(skill_path)
    bullets = re.findall(r"^- ([a-z_, ]+): ", skill, re.MULTILINE)
    named = [name for bullet in bullets for name in bullet.split(", ")]
    schema = yaml.safe_load(_text(contract_path))["input_schema"]["properties"]
    assert sorted(named) == sorted(set(schema) - {"change_id", "head_sha"})
    assert "guidance_slots" in skill and "guidance_slot.home" in skill


def test_code_review_skill_applies_the_persona_prompt() -> None:
    _applies_the_prompt(CODE_REVIEW, CODE_REVIEWER)


def test_code_review_skill_says_how_a_session_gets_every_input() -> None:
    _names_every_input(CODE_REVIEW, CODE_REVIEWER)


def test_code_review_skill_names_nothing_of_this_repository() -> None:
    assert _findings_if_shipped(CODE_REVIEW) == []
    assert not (_common.ROOT / "ontheloop/guidance/skills/code-review.md").exists()


def test_plan_critique_skill_applies_the_persona_prompt() -> None:
    _applies_the_prompt(PLAN_CRITIQUE, PLAN_CRITIC)


def test_plan_critique_skill_says_how_a_session_gets_every_input() -> None:
    _names_every_input(PLAN_CRITIQUE, PLAN_CRITIC)


def test_plan_critique_skill_names_nothing_of_this_repository() -> None:
    assert _findings_if_shipped(PLAN_CRITIQUE) == []
    assert not (_common.ROOT / "ontheloop/guidance/skills/plan-critique.md").exists()
