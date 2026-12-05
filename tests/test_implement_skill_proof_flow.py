"""Content tests: the implement skill and command point at the post-merge proof flow (rec-5903)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = (ROOT / ".claude/skills/implement/SKILL.md").read_text(encoding="utf-8")
COMMAND = (ROOT / ".claude/commands/implement.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find("\n### ", start + len(heading))
    return text[start:] if nxt == -1 else text[start:nxt]


def _commit_flow() -> str:
    return _section(SKILL, "### IMPLEMENTATION Commit Flow")


def test_commit_flow_opens_the_proof_pr_for_proof_gated_plans() -> None:
    flow = _commit_flow()
    item6 = flow[flow.index("\n6. ") :]
    for literal in ("docs/contracts/post-merge-proof.yaml", "docs/plans/proof/", "UNPROVEN", "premerge"):
        assert literal in item6, literal
    gate = _section(SKILL, "### V3 Merge Gate")
    after = gate[gate.index("After merge") :]
    assert "proof-gated" in after and "Commit Flow" in after


def test_commit_flow_drops_the_trailer_and_flips_for_proof_gated_plans() -> None:
    flow = _commit_flow()
    head = flow[: flow.index("\n1. ")]
    lines = [ln for ln in head.splitlines() if "proof-gated" in ln]
    assert any("post-merge-proof.yaml" in ln and "trailer" in ln and "criterion flip" in ln for ln in lines), lines
    assert "PROOF-GATED" in COMMAND and "post-merge-proof.yaml" in COMMAND


def test_closeout_fallback_never_follows_a_proof_gated_refusal() -> None:
    flow = _commit_flow()
    step5 = flow[flow.index("\n5. ") : flow.index("\n6. ")]
    assert "other per-rec log line" not in step5
    clauses = [c for c in step5.replace("\n", " ").split(";") if "PROOF-GATED" in c]
    assert clauses and any("open" in c and "never" in c and "fallback" in c for c in clauses), clauses
