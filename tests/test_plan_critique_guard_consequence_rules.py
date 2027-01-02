"""rec-5526: guard input check (5c) and consequence-based blocking in the one prompt both critic lanes apply."""

import hashlib
from pathlib import Path

import yaml

_SKILL = Path(".claude/skills/plan-critique/SKILL.md")
_PERSONA = Path("docs/contracts/personas/plan_critic.yaml")
_PHASE_2B_SHA256 = "55844ddb9f9559b9b0f8d9cc4af92d07cb386ed1436c2cef68297348753dbe3e"  # pragma: allowlist secret


def _norm(text: str) -> str:
    return " ".join(text.split())


def _skill() -> str:
    return _norm(_SKILL.read_text(encoding="utf-8"))


def _contract() -> dict:
    return yaml.safe_load(_PERSONA.read_text(encoding="utf-8"))


def _template() -> str:
    return _norm(_contract()["prompt_template"])


def _the_skill_applies_the_prompt() -> None:
    assert f"Its task is the prompt_template of {_PERSONA}" in _skill()


def test_5c_guard_trigger_list_and_input_forms_in_both_lanes() -> None:
    template = _template()
    step = template[template.index("[step 5c]") : template.index("[step 5d]")]
    for phrase in (
        "from round 1",
        "a hook",
        "a scripts/checks check",
        "an IAM or boundary statement",
        "a sandbox",
        "a governance cap",
        "unknown, malformed, substituted, grouped or indirect, a present key with a bad value",
        "the identity and limits it runs under",
        "is blocking",
    ):
        assert phrase in step, phrase
    _the_skill_applies_the_prompt()


def test_consequence_rule_in_both_lanes() -> None:
    template = _template()
    for phrase in (
        "what reaches main if left unfixed and which control fails first",
        "(a) wrong behaviour, a wrong guarantee or a wrong operator-read instruction would reach main",
        "(b) the build could not finish inside the plan's scope",
        "(c) it needs an operator decision",
        "never a nit",
    ):
        assert phrase in template, phrase
    assert "when unsure" not in template
    _the_skill_applies_the_prompt()


def test_closure_steps_clause_removed_from_both_lanes() -> None:
    assert "closure steps must distinguish" not in _skill()
    assert "closure steps must keep apart" not in _template()


def test_persona_contract_version_and_checks_enum() -> None:
    c = _contract()
    assert c["contract_version"] >= 3
    enum = c["output_schema"]["properties"]["checks"]["items"]["properties"]["check"]["enum"]
    assert "5c" in enum
    assert "12" not in enum


def test_constraint_conflicts_merged_into_item_6() -> None:
    template = _template()
    assert "[step 6] Decision and constraint conflicts" in template
    assert "[step 12]" not in template


def test_phase_2b_frame_lock_section_is_byte_identical() -> None:
    text = _contract()["prompt_template"]
    section = text[text.index("Phase 2b, frame challenge") : text.index("[step 13]")]
    assert hashlib.sha256(section.encode("utf-8")).hexdigest() == _PHASE_2B_SHA256
