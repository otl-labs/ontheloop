"""The status the plan-critic-flip criteria read: met only once the plan's proof file is all-PASS, else open."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks.verification import proof_file

SLUG = "plan-critic-flip"
CRITERIA = ("c1", "c2", "c4", "c5")


def expected_status(root: Path) -> str:
    plan = yaml.safe_load((root / proof_file.plan_rel(SLUG)).read_text(encoding="utf-8"))
    path = root / proof_file.proof_rel(SLUG)
    proof = proof_file.parse(path.read_text(encoding="utf-8"))[0] if path.exists() else None
    return "met" if proof_file.all_pass(proof, proof_file.gated_steps(plan)) else "open"
