"""The routine in-session reviewers are gone; each stays only as its outage fallback (T4.28 c7, rec-8046; T4.29
c6, rec-8047)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DUAL_RUN = "docs/contracts/persona-dual-run.yaml"
SWITCH = "gates.code_reviewer.verdict_source"
AUDITS = "audits/dual-run/plan_critic_sample"
AUDIT_FIELDS = {
    *("merge_sha", "plan", "stratum", "batch_start", "audit_verdict", "critic_turn_warned", "audit_run_ref"),
    *("judge_run_ref", "findings", "audited_on", "registration_sha256"),
}
AUDIT_SHAPES = {
    **dict.fromkeys(("merge_sha", "batch_start"), r"[0-9a-f]{40}"),
    **dict.fromkeys(("audit_run_ref", "judge_run_ref"), r"\S+"),
    "registration_sha256": r"[0-9a-f]{64}",
    "plan": r"docs/plans/PLAN-[a-z0-9-]+\.yaml",
}


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_implement_keeps_the_in_session_code_review_only_as_the_outage_fallback() -> None:
    command, skill = _text(".claude/commands/implement.md"), _text(".claude/skills/implement/SKILL.md")
    for text in (command, skill):
        assert not re.search(r"dual[- ]run|run hold|head review|T4\.28 c5", text, re.I)
    step5 = _flat(command.split("## Step 5: Code Review", 1)[1].split("\n## Step 6", 1)[0])
    assert "On `actions`, dispatch no review here" in step5
    assert "On `in_session`, the rest of this step applies" in step5
    before, rest = skill.split("\n## Code Review Protocol (outage fallback for Workflow Step 5)\n", 1)
    fallback, after = rest.split("\n## ", 1)
    opening = _flat(fallback.split("### Trigger", 1)[0])
    assert opening.startswith(f"Applies only while `{SWITCH}` reads `in_session` on origin/main")
    assert "Decision 264 cl.5" in opening and "On `actions`, dispatch no review" in opening
    assert "Invoke the `code-review` skill" in fallback
    assert "Invoke the `code-review` skill" not in before + after


def test_the_ended_code_review_audit_and_its_tools_are_gone() -> None:
    doc = yaml.safe_load(_text(DUAL_RUN))
    assert "samples" not in doc
    row = doc["personas"]["code_reviewer"]
    assert row["status"] == "closed" and row["n"] is None
    assert doc["contract"]["evaluator"]["agent_surface"] == ".claude/commands/plan.md"
    assert not (ROOT / "scripts/personas/disposition").exists()
    assert not (ROOT / "scripts/personas/dual_run_seed_variants.py").exists()


def test_t4_28_c7_reads_met_by_this_plan() -> None:
    items = yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))["tier_items"]
    item = next(i for i in items if i["id"] == "T4.28")
    c7 = next(c for c in item["exit_criteria"] if c["id"] == "c7")
    assert (c7["status"], c7["met_by"]) == ("met", "code-reviewer-remove")


def _section(text: str, heading: str, end: str) -> str:
    return _flat(text.split(heading, 1)[1].split(end, 1)[0])


def test_plan_keeps_the_in_session_critique_only_as_the_outage_fallback() -> None:
    plan = _text(".claude/commands/plan.md")
    gate = _section(plan, "## Step 9: Plan Critique Gate (MANDATORY)", "\n### ")
    assert "When gates.plan_critic.verdict_source reads actions on origin/main, run the Actions critique lane below." in gate
    assert "is only its outage fallback, used while the row reads in_session (Decision 264 cl.5)" in gate
    assert "dispatch each round on a clean pushed head and write nothing in the checkout until it returns" in gate
    hold = _section(plan, "### Dual-run critique pairing (T4.29 c4 trial)", "\n### ")
    assert "Push hold: while the decision_scout row of `docs/contracts/persona-dual-run.yaml` is" in hold
    assert "plan_critic" not in hold
    assert "plan_critic" not in _section(plan, "### Dual-run blindness (T4.29 c4, T4.30 c4)", "\n## ")
    assert "personas.plan_critic" not in plan
    skill = _flat(_text(".claude/skills/planning/SKILL.md"))
    assert "when `gates.plan_critic.verdict_source` reads actions, plan.md Step 9's Actions critique lane replaces it" in skill


def test_the_ended_plan_audits_leave_only_their_records() -> None:
    doc = yaml.safe_load(_text(DUAL_RUN))
    assert "samples" not in doc
    row = doc["personas"]["plan_critic"]
    assert row["status"] == "closed" and row["n"] is None
    assert not (ROOT / "scripts/personas/plan_critic_sample.py").exists()
    coordinator = yaml.safe_load(_text("docs/contracts/coordinator.yaml"))
    assert "persona_samples" not in coordinator["coordinator_operations"]
    audits: Counter[str] = Counter()
    misses: Counter[str] = Counter()
    for path in sorted((ROOT / AUDITS).glob("*.yaml")):
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert path.name == f"{record['merge_sha'][:12]}.yaml" and set(record) == AUDIT_FIELDS
        for field, shape in AUDIT_SHAPES.items():
            value = record[field]
            assert (value is None and field == "judge_run_ref") or re.fullmatch(shape, value), (path.name, field)
        for finding in record["findings"]:
            assert set(finding) == {"ruling", "nature", "cause_class", "self_consistency"}, path.name
            assert finding["ruling"] in {"real", "minor", "not_real", "cannot_tell"}, path.name
            assert finding["nature"] in {None, "intent", "mechanics"}, path.name
            assert finding["cause_class"] in {None, *row["disposition"]["cause_class"]}, path.name
            assert isinstance(finding["self_consistency"], bool), path.name
        start = record["batch_start"][:8]
        audits[start] += 1
        misses[start] += any(finding["ruling"] == "real" for finding in record["findings"])
    assert audits == {"c195511f": 30, "ce895937": 30}
    assert misses == {"c195511f": 12, "ce895937": 8}


def test_t4_29_c6_reads_met_by_this_plan() -> None:
    items = yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))["tier_items"]
    item = next(i for i in items if i["id"] == "T4.29")
    c6 = next(c for c in item["exit_criteria"] if c["id"] == "c6")
    assert (c6["status"], c6["met_by"]) == ("met", "plan-critic-remove")


def test_step_6_names_no_rule_of_the_ended_trial() -> None:
    step6 = _section(_text(".claude/commands/plan.md"), "## Step 6: Project Alignment", "\n## ")
    assert not re.search(r"blindness|push hold|dual[- ]run", step6, re.I)
    for kept in (
        "An Actions plan_critic check on a head pushed before 'write the plan' is no critique round and is not read.",
        "as one head and push it; re-scout on that pushed head",
        "incorporate it into the draft, commit it, push it, run `bin/venv-python -m scripts.roadmap.plan_fingerprint",
    ):
        assert kept in step6, kept
    boundary = yaml.safe_load(_text("config/agent/executor/capabilities.yaml"))["boundary_patterns"]
    assert "audits/dual-run/" in boundary and "docs/contracts/persona-dual-run.yaml" not in boundary
