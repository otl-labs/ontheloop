"""The v5 [v3 evidence] rule: one text read by both review lanes (rec-5856, rec-4908)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.ci import terraform_personal_plan_report
from scripts.personas import review_input
from scripts.roadmap import vp_evidence
from scripts.roadmap.plan_document import load

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/contracts/personas/code_reviewer.yaml"
CODE_REVIEW = ROOT / ".claude/skills/code-review/SKILL.md"
IMPLEMENT = ROOT / ".claude/skills/implement/SKILL.md"
PLAN = ROOT / "docs/plans/PLAN-after-merge-review-rules.yaml"
TRUSTED_WORKFLOW = ROOT / ".github/workflows/terraform-plan-trusted.yml"


def _rule() -> str:
    template = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["prompt_template"]
    start = template.index("[v3 evidence]")
    return template[start : template.index("Result.", start)]


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    return text[start : text.index("\n---\n", start)]


def test_post_merge_readback_steps_need_no_pre_merge_evidence() -> None:
    rule = _rule()
    assert "after_merge: true" in rule and "step <N> | after_merge | pending" in rule
    assert vp_evidence.PENDING_HEADING in rule
    assert "A plan whose post-deploy steps are all after_merge needs no run URL" in " ".join(rule.split())
    doc = load(str(PLAN))
    assert doc.verification_tier == "V3"
    assert vp_evidence.pre_merge_post_deploy_steps(doc) == []
    pending = vp_evidence.pending_block(doc).splitlines()
    assert pending[0] == vp_evidence.PENDING_HEADING
    assert all(re.fullmatch(r"step \d+ \| after_merge \| pending", line) for line in pending[1:])
    assert [int(line.split()[1]) for line in pending[1:]] == vp_evidence.after_merge_steps(doc)


def test_both_lanes_read_one_v3_rule() -> None:
    skill = CODE_REVIEW.read_text(encoding="utf-8")
    assert "git show origin/main:docs/contracts/personas/code_reviewer.yaml" in skill
    assert "scripts/personas/review_input.py" in skill
    assert "Raise a" not in skill and "run URL" not in skill and "after_merge" not in skill
    guidance = review_input._guidance(ROOT)
    for literal in ("admin_out_of_band:", "pre_merge_live_plan:", "merge_applied:", "trusted_plan_comment:"):
        assert literal in guidance
    implement = IMPLEMENT.read_text(encoding="utf-8")
    gate = _section(implement + "\n---\n", "### V3 Merge Gate")
    for literal in (
        "docs/contracts/personas/code_reviewer.yaml",
        "[v3 evidence]",
        "scripts.roadmap.vp_evidence",
        "admin_out_of_band.pre_merge_live_plan",
    ):
        assert literal in gate
    assert "Do NOT merge a V3 plan without this posted evidence artifact" not in implement
    rule = _rule()
    for forbidden in ("terraform/personal", "github-actions", "###"):
        assert forbidden not in rule


def test_review_guidance_carries_the_trusted_plan_comment() -> None:
    lines = review_input._guidance(ROOT).splitlines()
    start = lines.index("merge_applied:")
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        block.append(line)
    guidance = yaml.safe_load("\n".join(block))["merge_applied"]
    comment = guidance["trusted_plan_comment"]
    assert comment["first_line"] == terraform_personal_plan_report.HEADER
    assert comment["author_login"] == "github-actions[bot]"
    states = [line.removeprefix("State: ") for line in comment["artifact_states"]]
    assert states[:2] == ["CHANGES", "NO_CHANGES"]
    assert set(states[2:]) <= set(terraform_personal_plan_report.REFUSAL_CATEGORIES)
    assert {"OVERLAY_REFUSED", "SCREEN_REFUSED"} <= set(states)
    workflow = yaml.safe_load(TRUSTED_WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get("on") or workflow[True]
    paths = triggers["pull_request_target"]["paths"]
    assert [p.removesuffix("**") for p in paths] == guidance["roots"]
