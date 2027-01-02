"""The routine in-session reviewers and their comparison with the GitHub personas are gone; each reviewer stays only as its
outage fallback (T4.28 c7, rec-8046; T4.29 c6, rec-8047; T4.30 c6, rec-8048)."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SWITCH = "gates.code_reviewer.verdict_source"
SCOUT_SWITCH = "gates.decision_scout.verdict_source"
RETIRED = (
    *("docs/contracts/persona-dual-run.yaml", "scripts/personas/dual_run", "scripts/personas/dual_run_seeds.py"),
    *("scripts/personas/dual_run_scout_seeds.py", "scripts/personas/dual_run_seed_variants.py"),
    *("scripts/personas/disposition", "scripts/personas/plan_critic_sample.py"),
)
RECORDS = {"plan_critic": 106, "code_reviewer": 2}
RECORD_FIELDS = {
    *("persona", "head_sha", "change_id", "in_session_run_ref", "actions_run_ref", "subject", "kind", "erring_lane"),
    *("cause_class", "deterministic_candidate", "check_sketch", "disposed_on", "registration_sha256"),
}
KINDS = {"break", "divergent_high", "actions_only_high", "under_graded", "unstable"}
ERRING_LANES = {
    *("actions_miss", "actions_false_alarm", "in_session_miss", "in_session_false_alarm", "both_defensible", "unstable"),
    "subject_mismatch",
}
CAUSES = {"out_of_reach", "severity_grading", "repo_rule_knowledge", "plan_conformance", "test_gap", "wrong_anchor"}
CAUSES_OF = {"plan_critic": CAUSES | {"input_asymmetry", "cite_gap"}, "code_reviewer": CAUSES}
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
    assert not [rel for rel in RETIRED if (ROOT / rel).exists()]
    out = _text(".claude/skills/code-review/SKILL.md").split("## Output Format", 1)[1]
    assert "git rev-parse HEAD" in out and "git status --porcelain --untracked-files=no" in out
    assert "neither is ever null" in out
    assert '"subject_sha": "[git rev-parse HEAD]"' not in out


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
    skill = _flat(_text(".claude/skills/planning/SKILL.md"))
    assert "when `gates.plan_critic.verdict_source` reads actions, plan.md Step 9's Actions critique lane replaces it" in skill


def test_the_ended_plan_audits_leave_only_their_records() -> None:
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
            assert finding["cause_class"] in {None, *CAUSES_OF["plan_critic"]}, path.name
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


def test_the_dual_run_comparison_is_gone_and_the_scout_fallback_stays() -> None:
    plan = _text(".claude/commands/plan.md")
    assert not re.search(r"dual[- ]run|push hold|blindness|calibrating|counted streak", plan, re.I)
    assert not [rel for rel in RETIRED if (ROOT / rel).exists()]
    step6 = _section(plan, "## Step 6: Project Alignment", "\n## Step 7")
    recon, lane = step6.split("### Actions scout lane (T4.30 c5)", 1)
    assert (
        SCOUT_SWITCH in recon
        and "on `in_session` the rest of this paragraph applies as written" in recon
        and "Decision 264 cl.5" in lane
    )
    assert "Decision Scout Gate" in recon and (ROOT / ".claude/skills/decision-scout/SKILL.md").is_file()
    step9 = _section(plan, "## Step 9: Plan Critique Gate (MANDATORY)", "\n### ")
    assert "Never rewrite the history of an open plan PR" in step9
    assert "are carried from the PR's earlier heads, and a rewrite drops those heads from the PR" in step9
    items = yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))["tier_items"]
    c6 = next(c for i in items if i["id"] == "T4.30" for c in i["exit_criteria"] if c["id"] == "c6")
    assert (c6["status"], c6["met_by"]) == ("met", "dual-run-remove")


def test_the_comparison_records_stay_readable() -> None:
    for persona, count in RECORDS.items():
        paths = sorted((ROOT / "audits/dual-run" / persona).glob("*.yaml"))
        assert len(paths) == count, persona
        for path in paths:
            record = yaml.safe_load(path.read_text(encoding="utf-8"))
            assert set(record) == RECORD_FIELDS and record["persona"] == persona, path.name
            subject = hashlib.sha256(record["subject"].encode("utf-8")).hexdigest()
            assert path.name == f"{record['head_sha'][:12]}-{subject[:12]}.yaml"
            assert record["kind"] in KINDS and record["erring_lane"] in ERRING_LANES, path.name
            assert record["cause_class"] in CAUSES_OF[persona], path.name
            assert isinstance(record["deterministic_candidate"], bool) and len(record["check_sketch"]) <= 200, path.name


def test_plan_opens_a_draft_pr_and_marks_it_ready_after_the_critique() -> None:
    plan = _text(".claude/commands/plan.md")
    step8 = plan.split("## Step 8", 1)[1].split("## Step 9", 1)[0]
    step11 = plan.split("## Step 11", 1)[1].split("## Step 12", 1)[0]
    assert "draft=true" in step8 and 'title="plan({slug}): <summary>"' in step8 and "close the draft plan PR" in step8
    assert "validate_plan_documents" in step8 and "exempt" in step8
    assert "update-branch" in step11 and "git pull --ff-only" in step11 and "markPullRequestReadyForReview" in step11
    assert "git rebase origin/main" not in step11 and "--force-with-lease" not in step11
    assert "Mark the draft ready" in step11
    wake = _flat(yaml.safe_load(_text("docs/contracts/coordinator.yaml"))["coordinator_operations"]["dependency_wakeups"])
    assert "update-branch" in wake and "never rebase or force-push" in wake and "its verdict can be carried" in wake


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
