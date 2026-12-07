"""post-merge-proof.yaml step_shapes: every reader of a verification step's fields agrees with the table (rec-6123)."""

from __future__ import annotations

import itertools
import re
from typing import Any

import yaml

from scripts.checks.verification import post_merge_proof
from scripts.roadmap import vp_evidence
from scripts.roadmap.plan_document import PlanDocument
from tests.fixtures import merge_step_repos as fx
from tests.fixtures.plan_document_helpers import _mutate

CONTRACT = "docs/contracts/post-merge-proof.yaml"
READERS = ("plan_document", "due_days_findings", "circular_steps", "own_rec_read_steps", "vp_evidence")


def _table() -> dict[str, Any]:
    return yaml.safe_load((fx.REAL_ROOT / CONTRACT).read_text(encoding="utf-8"))["step_shapes"]


def _norm(path: str) -> str:
    return re.sub(r"\s+", " ", (fx.REAL_ROOT / path).read_text(encoding="utf-8"))


def _matches(row: dict[str, Any], phase: str, after_merge: bool, due: str, names: bool) -> bool:
    want = {"phase": phase, "after_merge": after_merge, "due_days": due, "names_own_rec": names}
    return all(row[k] == "any" or row[k] == v for k, v in want.items())


def _plan(phase: str, after_merge: bool, due: str, names: bool) -> dict[str, Any]:
    step: dict[str, Any] = {
        "step": 1, "phase": phase, "action": "a", "expected": "ok", "fix_if": "f",
        "command": "echo rec-1" if names else "echo ok",
    }  # fmt: skip
    if after_merge:
        step |= {"after_merge": True, "after_merge_reason": "r"}
    if due == "int":
        step["after_merge_due_days"] = 3
    prover = dict(step, step=2, command="echo ok", after_merge=True, after_merge_reason="r", after_merge_due_days=3)
    prover["phase"] = "post-deploy"
    return _mutate(verification_tier="V3", verification_plan=[step, prover], bundled_recommendations=["rec-1"])


def _verdicts(data: dict[str, Any]) -> dict[str, str]:
    try:
        doc: PlanDocument | None = PlanDocument.model_validate(data)
    except ValueError:
        doc = None
    out = {"plan_document": "ok" if doc else "refuse"}
    findings = vp_evidence.due_days_findings({"p": doc}, (), {f"PLAN-{doc.slug}.yaml"}) if doc else None
    out["due_days_findings"] = "na" if doc is None else ("refuse" if any("step 1" in f for f in findings or []) else "ok")
    on_step = lambda messages: any(m.startswith("step 1:") for m in messages)  # noqa: E731
    out["circular_steps"] = "refuse" if on_step(post_merge_proof.circular_steps(data)) else "ok"
    out["own_rec_read_steps"] = "refuse" if on_step(post_merge_proof.own_rec_read_steps(data, None)) else "ok"
    if doc is None:
        out["vp_evidence"] = "na"
    elif 1 in vp_evidence.pre_merge_post_deploy_steps(doc):
        out["vp_evidence"] = "pre_merge"
    else:
        out["vp_evidence"] = "pending" if "step 1 | after_merge | pending" in vp_evidence.pending_block(doc) else "none"
    return out


def test_every_reader_agrees_with_the_step_shapes_table() -> None:
    table = _table()
    rows = table["rows"]
    for row in rows:
        assert set(READERS) <= set(row) and isinstance(row["legal"], bool) and row["runner"]
        assert not {r for r in row if r.endswith("_steps") or r in READERS} - set(table["readers"])
        if row["legal"]:
            assert all(row[r] in ("ok", "pre_merge", "pending", "none") for r in READERS)
        else:
            assert any(row[r] == "refuse" for r in READERS)
    assert "plan_document" in table["readers"] and "code_reviewer" in table["readers"]
    for phase, after_merge, due, names in itertools.product(
        ("pre-deploy", "post-deploy"), (False, True), ("none", "int"), (False, True)
    ):
        hits = [r for r in rows if _matches(r, phase, after_merge, due, names)]
        combo = (phase, after_merge, due, names)
        assert len(hits) == 1, f"{combo}: the table must match exactly one row, found {len(hits)}"
        got = _verdicts(_plan(phase, after_merge, due, names))
        assert {r: hits[0][r] for r in READERS} == got, combo


def test_prose_readers_match_the_table() -> None:
    reviewer = _norm("docs/contracts/personas/code_reviewer.yaml")
    assert "(a) A post-deploy step without after_merge: true needs a posted evidence artifact in change_evidence" in reviewer
    assert '(b) A step with after_merge: true needs instead the line "step <N> | after_merge | pending"' in reviewer
    assert 'An after_merge row reads "pending (after_merge)"' in _norm(".claude/skills/implement/SKILL.md")
    sentence = "no post-deploy verification step's command names one of them: it reads the rec open before merge"
    assert sentence in _norm("docs/contracts/personas/plan_critic.yaml")
    assert "no post-deploy VP step names a listed rec (blocking): before merge it reads open" in _norm(
        ".claude/skills/plan-critique/SKILL.md"
    )
    assert (
        "no post-deploy VP step names them (the merge closeout proves closure; `post-merge-proof.yaml` step_shapes)"
        in _norm(".claude/skills/planning/SKILL.md")
    )
    assert "names none of them on a post-deploy step (the merge closeout proves closure)" in _norm(
        "docs/contracts/personas/plan_agent.yaml"
    )
    retired = (
        "verify each closed in",
        "verifies each rec closed",
        "verifies each listed rec closed",
        "a VP step that verifies each rec closed",
        "a VP step to verify each rec closed",
    )
    for path in (
        "docs/contracts/personas/plan_critic.yaml",
        "docs/contracts/personas/plan_agent.yaml",
        ".claude/skills/planning/SKILL.md",
        ".claude/skills/plan-critique/SKILL.md",
        "docs/contracts/personas/code_reviewer.yaml",
        ".claude/skills/implement/SKILL.md",
    ):
        text = _norm(path)
        assert not [p for p in retired if p in text], path
