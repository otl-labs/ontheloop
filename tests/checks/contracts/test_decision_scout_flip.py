"""rec-8063 acceptance (T4.30 c5, PLAN-decision-scout-flip): the decision scout's verdict comes from its GitHub check, /plan
Step 6 follows the row, and the contracts, roadmap and Decisions carry the words."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.personas.dual_run import registration
from scripts.session import merge_checks as mc

_REPO = Path(__file__).resolve().parents[3]
_CONFIG = "docs/contracts/project-configuration.yaml"
_PLAN_MD = ".claude/commands/plan.md"
_LANE = "### Actions scout lane (T4.30 c5)"


def _text(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def _flat(rel: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^\s*> ?", " ", _text(rel), flags=re.MULTILINE))


def _row(row_id: str) -> dict:
    return next(r for r in yaml.safe_load(_text(_CONFIG))["settings"] if r["id"] == row_id)


def test_the_decision_scout_verdict_comes_from_actions() -> None:
    sources = mc.verdict_sources(_text(_CONFIG))
    assert isinstance(sources, dict), sources
    assert sources["decision_scout"] == "actions"
    assert mc.persona_check_name("decision_scout") in mc.persona_checks(sources, "plan")
    assert _row("gates.decision_scout.advisory_runs")["defaults"] == {"local": "enabled", "cloud": "enabled"}
    assert "fail closed" in _row("gates.decision_scout.advisory_runs")["basis"]
    assert _PLAN_MD in _row("gates.decision_scout.verdict_source")["readers"]


def test_plan_step_6_follows_the_row() -> None:
    step6 = _text(_PLAN_MD).split("## Step 6: Project Alignment", 1)[1].split("\n## Step 7", 1)[0]
    recon, lane = step6.split(_LANE, 1)
    lane = lane.split("### Alignment Sign-off", 1)[0]
    switch = recon.index("read gates.decision_scout.verdict_source from origin/main")
    assert switch < recon.index("Dispatch and handle verdicts per the planning skill")
    for phrase in (
        "persona-verdict/decision_scout",
        "gates.verdict_app.app_id",
        "decision_scout.json",
        "persona-verdict-input v1",
        "gate_run_id",
        "is no critique round",
        "Decision 264 cl.5",
        "the sign-off names each BLOCK cleared by an answer",
        "never a re-run (Decision 312)",
        "only the operator's own merge in the GitHub UI passes it (Decision 262)",
    ):
        assert phrase in lane, phrase


def test_contracts_read_the_selected_lane() -> None:
    row = yaml.safe_load(_text(registration.PATH))["personas"]["decision_scout"]
    assert row["status"] == "closed" and row["n"] is None
    alignment = yaml.safe_load(_text("docs/contracts/project-alignment.yaml"))
    assert alignment["carriers"]["pr_flow"]["status"] == "live"
    assert "gates.decision_scout.verdict_source" in alignment["tasks"][0]["performed_by"]


def test_the_seed_test_record_supports_the_flip() -> None:
    record = yaml.safe_load(_text("audits/dual-run/decision_scout_seed_test/2027-01.yaml"))
    assert re.fullmatch(r"[0-9a-f]{64}", record["seed_key_sha256"])
    assert record["plans"] == 9 and record["runs_per_plan"] == 2
    assert record["block_runs"] == {"expected": 12, "blocked": 11}, "the one miss is recorded, never rounded away"
    assert record["ruled_by"].startswith("operator, 2027-01-01") and "rec-8107" in record["ruled_by"]
    assert re.fullmatch(r"[0-9a-f]{40}", record["image_source_commit"])
    assert set(record) == {
        "schema_version", "persona", "seed_key_sha256", "image_source_commit", "plans", "runs_per_plan",
        "block_runs", "flag_runs", "ruled_by",
    }, "totals only: which plan holds which fault stays private"  # fmt: skip


def test_roadmap_and_decisions_record_the_flip() -> None:
    items = [i for i in yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))["tier_items"] if i["id"] == "T4.30"]
    crit = {c["id"]: c for c in items[0]["exit_criteria"]}
    for cid in ("c1", "c2", "c4", "c5"):
        assert crit[cid]["status"] == "met" and crit[cid]["met_by"] == "decision-scout-flip", cid
        assert "PLAN-decision-scout-flip, rec-8063" in crit[cid]["text"], cid
    for phrase in ("operator discretion", "One of the 12 such runs was not", "rec-8107", "Counter-evidence"):
        assert phrase in crit["c4"]["text"], phrase
    decisions = _flat("docs/DECISIONS.md")
    assert "cl.4's dual-run stage for decision_scout ends at its flip" in decisions
    assert "the operator's own merge stays clause 1's release valve" in decisions
    assert "A plan's author may answer a decision-scout BLOCK in the plan instead of pivoting" in decisions
    assert "Clause 2 has a second way to clear a BLOCK" in decisions
    assert "cl.4's residual on the carried scout verdict is closed" in decisions
