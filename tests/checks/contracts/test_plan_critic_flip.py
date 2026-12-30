"""rec-6253 acceptance (T4.29 c5, PLAN-plan-critic-flip): plan_critic reads actions on main, Step 9 is flag-conditional, the
dual-run row is closed with its post-merge sample registered, and the Decisions and coordinator rows carry the words."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.checks.verification import proof_file
from scripts.personas.dual_run import registration
from scripts.session import merge_checks as mc

_REPO = Path(__file__).resolve().parents[3]
_CONFIG = "docs/contracts/project-configuration.yaml"


def _text(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def _flat(rel: str) -> str:
    return re.sub(r"\s+", " ", _text(rel))


def _row(row_id: str) -> dict:
    return next(r for r in yaml.safe_load(_text(_CONFIG))["settings"] if r["id"] == row_id)


def test_plan_critic_verdict_source_reads_actions() -> None:
    sources = mc.verdict_sources(_text(_CONFIG))
    assert isinstance(sources, dict), sources
    assert sources["plan_critic"] == "actions"
    assert sources["decision_scout"] == "in_session"
    assert _row("gates.plan_critic.advisory_runs")["defaults"] == {"local": "enabled", "cloud": "enabled"}
    assert ".claude/commands/plan.md" in _row("gates.plan_critic.verdict_source")["readers"]


def test_plan_critic_row_is_closed_and_the_sample_is_registered() -> None:
    doc = yaml.safe_load(_text(registration.PATH))
    row = doc["personas"]["plan_critic"]
    assert row["status"] == "closed" and row["n"] is None
    sample = doc["samples"]["plan_critic"]
    assert sample["k"] == {"higher": 3, "small": 10}
    for key in ("standing", "subject", "strata", "selection", "run_protocol", "starter", "judge", "run_surface", "routing"):
        assert sample[key], key
    assert set(sample["routing"]) == {"intent", "mechanics"}
    assert "Decision 302" in sample["starter"] and "never T4.14 grades" in sample["standing"]


def test_plan_md_step_9_has_the_actions_lane() -> None:
    text = _text(".claude/commands/plan.md")
    assert "### Actions critique lane (T4.29 c5)" in text
    lane = _flat(".claude/commands/plan.md").split("### Actions critique lane (T4.29 c5)", 1)[1].split("Note: this gate", 1)[0]
    for phrase in (
        "gates.plan_critic.verdict_source",
        "persona-verdict/plan_critic",
        "gates.verdict_app.app_id",
        "gate_run_id",
        "plan_critic.json",
        "rerun-failed-jobs",
        "Decision 264 cl.5",
        "exactly one bookkeeping head",
        "Decision 287",
    ):
        assert phrase in lane, phrase
    assert "run the Actions critique lane below instead of that dispatch" in text
    assert "mark-ready starts no new critic run" in text


def test_the_actions_lane_names_the_results_artifact_by_attempt() -> None:
    lane = _flat(".claude/commands/plan.md").split("### Actions critique lane (T4.29 c5)", 1)[1].split("Note: this gate", 1)[0]
    assert "highest-numbered persona-verdict-results-<attempt> artifact" in lane
    assert "persona-verdict-results-fallback-<attempt> artifact's `plan_critic.json`" in lane


def test_the_actions_lane_wakes_where_verdicts_land() -> None:
    lane = _flat(".claude/commands/plan.md").split("### Actions critique lane (T4.29 c5)", 1)[1].split("Note: this gate", 1)[0]
    assert "on a self-wake at 11, 14, 20 and 30 minutes after the push" in lane
    assert "ending at the first wake on which that check has completed" in lane
    assert "at 10, 20 and 30 minutes" not in lane


def test_the_actions_lane_retries_a_missing_verdict_with_a_full_rerun() -> None:
    lane = _flat(".claude/commands/plan.md").split("### Actions critique lane (T4.29 c5)", 1)[1].split("Note: this gate", 1)[0]
    assert (
        'title starts with one of a closed list for a run that broke: "no result", "timed out", "persona exited non-zero", '
        '"unparseable output", "output failed its schema", or "failed: " with budget_exhausted, schema_invalid or '
        "launcher_no_result."
    ) in lane
    assert "The one retry is a full re-run (`POST repos/{owner}/{repo}/actions/runs/{run_id}/rerun`)" in lane
    assert "(review_incomplete, an input failure, injection_suspected) is answered in the plan or by the coordinator" in lane
    assert "never by a re-run" in lane


def test_coordinator_rows_read_the_draft_flow() -> None:
    doc = yaml.safe_load(_text("docs/contracts/coordinator.yaml"))
    steps = {s["step"]: s["rule"] for s in doc["lifecycle"]["steps"]}
    assert "or, before mark-ready, of the draft" in steps["critique"]
    assert steps["plan_pr"].startswith("Run validate_plan_documents as CI does before marking the plan PR ready")
    sample_rule = " ".join(str(doc["coordinator_operations"]["persona_samples"]).split())
    assert "samples key" in sample_rule and "Decision 302" in sample_rule


def test_t4_29_records_the_discretion_flip() -> None:
    roadmap = yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))
    item = next(i for i in _items(roadmap) if i.get("id") == "T4.29")
    crit = {c["id"]: c for c in item["exit_criteria"]}
    assert item["status"] == "in_progress"
    for cid in ("c1", "c2", "c4", "c5"):
        assert crit[cid]["status"] == "met" and crit[cid]["met_by"] == "plan-critic-flip", cid
    assert crit["c6"]["status"] == "open"
    if _turn_budget_proof_is_all_pass():
        assert crit["c3"]["status"] == "met" and crit["c3"]["met_by"] == "plan-critic-turn-budget"
    else:
        assert crit["c3"]["status"] == "open"
    assert "rec-6256" in crit["c3"]["text"]
    c4_text = crit["c4"]["text"]
    assert "rec-6253" in c4_text and "discretion" in c4_text and "CAP_READBACK_FIGURES" not in c4_text
    assert "samples.plan_critic" in crit["c6"]["text"]


def _turn_budget_proof_is_all_pass() -> bool:
    slug = "plan-critic-turn-budget"
    proof_path = _REPO / proof_file.proof_rel(slug)
    if not proof_path.exists():
        return False
    proof, _error = proof_file.parse(proof_path.read_text(encoding="utf-8"))
    plan = yaml.safe_load(_text(proof_file.plan_rel(slug)))
    return proof_file.all_pass(proof, proof_file.gated_steps(plan))


def _items(node: object) -> list[dict]:
    found: list[dict] = []
    if isinstance(node, dict):
        if "exit_criteria" in node:
            found.append(node)
        for value in node.values():
            found.extend(_items(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_items(value))
    return found


def test_decisions_record_the_sample_standing() -> None:
    text = _flat("docs/DECISIONS.md").replace(" > ", " ")
    assert text.count("PLAN-plan-critic-flip, rec-6253):") >= 2
    assert "cl.4's dual-run stage for plan_critic continues past its flip as a sampled post-merge comparison" in text
    assert "cl.1's exclusion of Decision 229 cl.4's dual-run stage covers plan_critic's post-flip sampled comparison" in text
    assert "samples.plan_critic" in text


def test_planning_skill_defers_to_the_actions_lane() -> None:
    text = _flat(".claude/skills/planning/SKILL.md")
    assert "when `gates.plan_critic.verdict_source` reads actions, plan.md Step 9's Actions critique lane replaces it" in text


def test_plan_md_lane_says_when_a_proceed_is_carried() -> None:
    lane = _flat(".claude/commands/plan.md").split("### Actions critique lane (T4.29 c5)", 1)[1].split("Note: this gate", 1)[0]
    for phrase in (
        "differs from the last PROCEED head only in plan-critique `gate_rounds` rows",
        "gets that PROCEED carried with no run",
        "`verdict PROCEED (carried from <sha>)`, Decision 313",
        "Applied wording, another gate's row, a changed sidecar or a scope file moved on main is judged afresh",
        "needs an Actions PROCEED of its own, run or carried, for the merge gate",
    ):
        assert phrase in lane, phrase


def test_roadmap_and_decision_229_record_the_carry() -> None:
    roadmap = yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))
    items = {i.get("id"): i for i in _items(roadmap)}
    for item_id, crit_id in (("T4.29", "c1"), ("T4.30", "c1"), ("T4.32", "c4")):
        text = {c["id"]: c for c in items[item_id]["exit_criteria"]}[crit_id]["text"]
        assert "rec-6254, operator 2026-12-22" in text and "(Decision 313)" in text, item_id
    decisions = _flat("docs/DECISIONS.md").replace(" > ", " ")
    assert "## Decision 313: A plan_critic PROCEED carries to a later plan-PR head" in decisions
    assert "**Amended by Decision 313 (2026-12-22):** cl.4's" in decisions
