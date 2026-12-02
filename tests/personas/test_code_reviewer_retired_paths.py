"""rec-5865: the persona definitions name no retired executor path."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PERSONAS = ROOT / "docs/contracts/executor-personas.yaml"
RETIRED = ("scripts/executor/", "execute_recommendation")


def _rows() -> list[dict]:
    return yaml.safe_load(PERSONAS.read_text(encoding="utf-8"))["personas"]


def test_code_reviewer_definitions_name_no_retired_executor_path() -> None:
    offenders: list[str] = []
    for row in _rows():
        files = [ROOT / row["contract"], ROOT / row["rendered_prompt"]]
        contract = yaml.safe_load((ROOT / row["contract"]).read_text(encoding="utf-8"))
        tether = contract.get("skill_tether")
        if tether:
            files.append(ROOT / ".claude/skills" / tether["skill"] / "SKILL.md")
        for path in files:
            text = path.read_text(encoding="utf-8")
            needles = RETIRED + (("postflight.py",) if row["persona"] == "code_reviewer" else ())
            offenders.extend(f"{path.relative_to(ROOT)}: {n}" for n in needles if n in text)
    assert not offenders, offenders
