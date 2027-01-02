"""Live evidence for a reviewer's guidance files (Decision 280 cl.3, Decision 235 cl.1, rec-5694).

For each verdict persona of this repository whose guidance slots are filled from files, the committed record of live runs
must be sound, and in the change that gives a slot its first text it must match the prompt and the files. The rules are in
scripts/persona_contracts/guidance_file_evidence.py. This check does not ship: the planted defects are private to the
prompts' author, and an adopter's guidance is held by the owner rule of validate_persona_contracts alone.

Not covered (Decision 181 cl.2): softening on a defect class that no case holds, or by a later edit (rec-5603); whether
the code-owner rule binds agents, or a named owner exists and has write access (rec-2827); a count started again after a
small change, whose ended runs stay under earlier; a record written by hand, which its pull request's review would have
to catch; a CODEOWNERS file at the root or under docs/, which GitHub reads and the owner rule reads as no owner.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks import _common, registry
from scripts.paths import current
from scripts.persona_contracts import guidance_file_evidence, guidance_owners
from scripts.persona_contracts.schema import load_index
from scripts.personas import execute


def _base_show(root: Path, rel: str) -> str | None:
    base = _common.run(["git", "merge-base", "origin/main", "HEAD"], capture_output=True, text=True, cwd=root)
    if base.returncode != 0:
        return None
    shown = _common.run(["git", "show", f"{base.stdout.strip()}:{rel}"], capture_output=True, text=True, cwd=root)
    return shown.stdout if shown.returncode == 0 else None


@registry.register("validate_persona_contract_guidance", owner="platform")
def validate_persona_contract_guidance(failed: list[str], root: Path | None = None) -> None:
    root = root or current().project_root
    try:
        reviewers = [row for row in load_index(root).personas if row.kind == "verdict"]
    except (OSError, ValueError, yaml.YAMLError) as exc:
        failed.append(f"guidance evidence: the persona index is unreadable ({type(exc).__name__})")
        registry.skipped("the persona index is unreadable")
        return
    for row in reviewers:
        try:
            slots = execute.guidance_slots(root, row.persona)
        except ValueError as exc:
            failed.append(f"guidance evidence: {row.persona}: {exc}")
            continue
        if guidance_owners.applies(row.kind, slots):
            failed.extend(guidance_file_evidence.evidence_failures(root, row.persona, _base_show))
    registry.examined(len(reviewers), unit="verdict_personas")
