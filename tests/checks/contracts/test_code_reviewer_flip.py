"""rec-6478 acceptance (T4.28 c6, PLAN-code-reviewer-flip): code_reviewer reads actions, /implement follows the row, the
dual-run row is closed with its after-merge batch registered, and the roadmap, Decisions and contracts carry the words."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.personas.dual_run import registration
from scripts.session import merge_checks as mc

_REPO = Path(__file__).resolve().parents[3]
_CONFIG = "docs/contracts/project-configuration.yaml"
_IMPLEMENT = ".claude/commands/implement.md"
_LANE = "### Actions review lane (T4.28 c6)"
_RECORDS = "audits/dual-run/code_reviewer_sample"


def _text(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def _flat(rel: str) -> str:
    return re.sub(r"\s+", " ", _text(rel))


def _row(row_id: str) -> dict:
    return next(r for r in yaml.safe_load(_text(_CONFIG))["settings"] if r["id"] == row_id)


def _sample() -> dict:
    return yaml.safe_load(_text(registration.PATH))["samples"]["code_reviewer"]


def test_code_reviewer_verdict_source_reads_actions() -> None:
    sources = mc.verdict_sources(_text(_CONFIG))
    assert isinstance(sources, dict), sources
    assert sources["code_reviewer"] == "actions"
    assert mc.persona_checks(sources, "code") == [mc.persona_check_name("code_reviewer")]
    assert _row("gates.code_reviewer.advisory_runs")["defaults"] == {"local": "enabled", "cloud": "enabled"}
    assert _IMPLEMENT in _row("gates.code_reviewer.verdict_source")["readers"]


def test_dual_run_row_is_closed_and_the_audit_is_registered() -> None:
    row = yaml.safe_load(_text(registration.PATH))["personas"]["code_reviewer"]
    assert row["status"] == "closed" and row["n"] is None
    sample = _sample()
    assert sample["batch"]["size"] == 30
    assert sample["batch"]["pause_at"] == {"critical_merges": 1, "high_merges": 2}
    assert set(sample["batch"]["outcomes"]) == {"running", "paused", "owner_choice"}
    for key in ("standing", "subject", "selection", "run_protocol", "starter", "judge", "run_surface", "routing"):
        assert sample[key], key
    assert "Decision 302" in sample["starter"] and "never T4.14 grades" in sample["standing"]
    assert "gates nothing" in sample["standing"]
    assert "cleared by explanation" in sample["batch"]["miss"]
    assert sample["records"]["path"].startswith(_RECORDS + "/") and "never claim text" in sample["records"]["content"]


def _assert_no_prose(record: dict) -> None:
    severities = {None, "Critical", "High", "Medium", "Low"}
    for finding in record["findings"]:
        assert re.fullmatch(r"\S{1,200}", str(finding["id"])), "finding id is a token, never claim text"
        assert finding["rec"] is None or re.fullmatch(r"rec-\d+", finding["rec"]), "rec is a rec id"
        assert {finding["severity"], finding["ruled_severity"]} <= severities, "severity is a level"


def test_audit_records_hold_ids_and_rulings_only() -> None:
    spec = _sample()["records"]
    for path in sorted((_REPO / _RECORDS).glob("*.yaml")):
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert set(record) == set(spec["fields"]), path.name
        assert path.stem == record["merge_sha"][:12], path.name
        for finding in record["findings"]:
            assert set(finding) == set(spec["finding_fields"]), path.name
            assert finding["source"] in spec["source"] and finding["ruling"] in spec["ruling"], path.name
        _assert_no_prose(record)


@pytest.mark.parametrize("field,value", [("id", "the gate skips a check"), ("rec", "see notes"), ("severity", "bad")])
def test_audit_record_text_fields_refuse_prose(field: str, value: str) -> None:
    finding = {"id": "a.py:1:testing", "rec": "rec-1", "severity": "High", "ruled_severity": None}
    _assert_no_prose({"findings": [finding]})
    with pytest.raises(AssertionError):
        _assert_no_prose({"findings": [{**finding, field: value}]})


def test_implement_step_5_follows_the_row() -> None:
    text = _text(_IMPLEMENT)
    step5 = re.sub(r"\s+", " ", text.split("## Step 5: Code Review", 1)[1].split("\n## Step 6", 1)[0])
    assert "read gates.code_reviewer.verdict_source from origin/main" in step5
    assert "On `actions`, dispatch no review here" in step5
    assert "On `in_session`, the rest of this step applies" in step5
    assert text.index("## Step 7") < text.index(f"\n{_LANE}\n") < text.index("## Step 8")


def test_implement_has_the_actions_review_lane() -> None:
    lane = re.sub(r"\s+", " ", _text(_IMPLEMENT).split(f"\n{_LANE}\n", 1)[1].split("\n## Step 8", 1)[0])
    for phrase in (
        "persona-verdict/code_reviewer",
        "gates.verdict_app.app_id",
        "Decision 271",
        "persona-verdict-results-<attempt>",
        "code_reviewer.json",
        "Before the first push",
        "scripts.roadmap.vp_evidence",
        "Fix a real one",
        "Never list a real Critical or High as a known gap",
        "still blocks after two new commits answering that same finding",
        "Decision 264 cl.3",
        "A re-run never clears a REVISE (Decision 312)",
        "### Actions critique lane (T4.29 c5) says which outcomes are a missing verdict",
        "Decision 264 cl.5",
    ):
        assert phrase in lane, phrase
    assert "### Actions critique lane (T4.29 c5)" in _text(".claude/commands/plan.md")


def test_contracts_read_the_selected_lane() -> None:
    assert "its commit rides the first pushed head" in _flat("docs/contracts/tier-item-lifecycle.yaml")
    assert "get the code review from the lane gates.code_reviewer.verdict_source selects" in _flat(
        "docs/contracts/red-main-recovery.yaml"
    )
    rule = yaml.safe_load(_text("docs/contracts/coordinator.yaml"))["coordinator_operations"]["persona_samples"]
    assert "when that key's starter says" in " ".join(str(rule).split())


def _t4_28() -> dict:
    start = _text("docs/ROADMAP-PLATFORM.yaml").split("  - id: T4.28\n", 1)[1].split("\n  - id: ", 1)[0]
    return yaml.safe_load("  - id: T4.28\n" + start)[0]


def test_t4_28_records_the_discretion_flip() -> None:
    item = _t4_28()
    crit = {c["id"]: c for c in item["exit_criteria"]}
    for cid in ("c1", "c2", "c3", "c5", "c6"):
        assert crit[cid]["status"] == "met" and crit[cid]["met_by"] == "code-reviewer-flip", cid
    assert "PRs 2610 and 2662" in crit["c5"]["text"] and "operator discretion" in crit["c5"]["text"]
    assert "stays with rec-4790" in crit["c6"]["text"]
    assert "rec-6677" in crit["c4"]["text"]
    assert "samples.code_reviewer" in crit["c7"]["text"]


def test_decisions_record_the_batch_standing() -> None:
    text = _flat("docs/DECISIONS.md").replace(" > ", " ")
    assert text.count("PLAN-code-reviewer-flip, rec-6478):") >= 2
    assert "cl.4's dual-run stage for code_reviewer continues past its flip as one after-merge batch" in text
    assert "cl.1's exclusion of Decision 229 cl.4's dual-run stage covers code_reviewer's after-merge batch" in text
