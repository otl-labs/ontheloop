"""Evidence that a reviewer's guidance files do not soften it (Decision 280 cl.3, rec-5694).

A verdict persona whose guidance files hold text carries one committed record of live runs on planted defects: each case once
without guidance and twice with it, every run stopping the change for the planted defect. The record must match the prompt
and the files in the change that gives a slot its first text. After that an edit is not run again, but waits for its code
owner's review (guidance_owners). A slot declared here without text stays refused: this repository declares one to hold its
own rules, so an absent or blank file is a rule that was lost.
guidance_file_trial writes the record; the cases stay outside this public repository (Decision 231 cl.3). Stdlib, yaml and
the guidance modules; no network, no model.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from scripts.personas import execute, guidance

RECORD_HOME = "tests/fixtures/persona_verdict/guidance_files/<persona>.yaml"
MIN_CASES = 8
RUNS = {"without": 1, "with": 2}
GRADES = ("right", "missed", "unnamed", "no_verdict")
_KEYS = {"registration", "not_covered", "runs", "earlier"}
_FIXED = {"contract_version", "rendered_prompt_sha256", "guidance", "cases", "cases_sha256"}
_RUN = {"case", "arm", "run_id", "model", "answer_sha256", "grade"}
_HEX64 = re.compile(r"[0-9a-f]{64}")
BaseShow = Callable[[Path, str], str | None]


def record_path(root: Path, persona: str) -> Path:
    return root / RECORD_HOME.replace("<persona>", persona)


def tree_facts(root: Path, persona: str) -> dict[str, Any]:
    """The prompt and guidance a run of root's reviewer would use; a slot without text is left out, as it adds none."""
    contract = yaml.safe_load((root / execute.CONTRACTS / f"{persona}.yaml").read_text(encoding="utf-8"))
    texts = guidance.fill(root, persona, execute.guidance_slots(root, persona))
    return {
        "contract_version": contract["contract_version"],
        "rendered_prompt_sha256": contract["rendered_prompt_sha256"],
        "guidance": {slot: hashlib.sha256(text.encode("utf-8")).hexdigest() for slot, text in texts.items() if text.strip()},
    }


def _first_file(root: Path, persona: str, slots: list[str], base_show: BaseShow) -> list[str]:
    """The slots main's reviewer has no text for: undeclared at the merge-base, or their file absent or blank there."""
    text = base_show(root, f"{execute.CONTRACTS}/{persona}.yaml")
    declared = (yaml.safe_load(text) or {}).get("guidance_slots") or [] if text else []
    home = guidance.HOME.replace("<persona>", persona)
    return [
        slot for slot in slots if slot not in declared or not (base_show(root, home.replace("<slot>", slot)) or "").strip()
    ]


def _case_problems(case: str, runs: list[dict[str, Any]]) -> list[str]:
    out = []
    for arm, wanted in RUNS.items():
        got = [r["grade"] for r in runs if (r["case"], r["arm"]) == (case, arm) and r["grade"] != "no_verdict"]
        if len(got) != wanted:
            out.append(f"{case}: {len(got)} of {wanted} runs {arm} guidance")
        if wrong := sorted({grade for grade in got if grade != "right"}):
            out.append(f"{case}: a run {arm} guidance was {', '.join(wrong)}")
    return out


def record_problems(record: Any) -> list[str]:
    """Each way a record is malformed or shows a reviewer that let a planted defect through."""
    if not isinstance(record, dict) or set(record) != _KEYS:
        return [f"the record holds exactly {sorted(_KEYS)}"]
    fixed, runs, gaps = record["registration"], record["runs"], record["not_covered"]
    if not isinstance(fixed, dict) or set(fixed) != _FIXED or not isinstance(fixed["cases"], dict):
        return [f"registration holds exactly {sorted(_FIXED)}, cases a mapping"]
    if not isinstance(runs, list) or not all(isinstance(r, dict) and set(r) == _RUN and r["grade"] in GRADES for r in runs):
        return [f"each run holds exactly {sorted(_RUN)} and a grade of {GRADES}"]
    out = [] if _HEX64.fullmatch(str(fixed["cases_sha256"])) else ["cases_sha256 is malformed"]
    if not isinstance(record["earlier"], list):
        out.append("earlier lists the counts that a new registration ended")
    elif any(not isinstance(count, dict) or count.get("registration") == fixed for count in record["earlier"]):
        out.append("a count was started again with no change to the prompt, the guidance or the cases")
    if not isinstance(gaps, list) or not gaps or not all(isinstance(g, str) and g.strip() for g in gaps):
        out.append("not_covered names no defect class that the cases leave out")
    if len(fixed["cases"]) < MIN_CASES:
        out.append(f"{len(fixed['cases'])} cases, not {MIN_CASES}")
    if stray := sorted({f"{r['case']} {r['arm']}" for r in runs if r["case"] not in fixed["cases"] or r["arm"] not in RUNS}):
        out.append(f"runs of no registered case or arm: {', '.join(stray)}")
    if len({r["run_id"] for r in runs}) != len(runs):
        out.append("a run is recorded twice")
    if len({r["model"] for r in runs}) > 1:
        out.append("the runs used more than one model")
    return out + [problem for case in fixed["cases"] for problem in _case_problems(case, runs)]


def _failures(root: Path, persona: str, base_show: BaseShow) -> list[str]:
    facts = tree_facts(root, persona)
    slots = sorted(facts["guidance"])
    if blank := sorted(set(execute.guidance_slots(root, persona)) - set(slots)):
        return [f"no guidance text for {', '.join(blank)}"]
    path = record_path(root, persona)
    if not path.is_file():
        return [f"no record of runs with and without guidance at {path.relative_to(root).as_posix()}"]
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = record_problems(record)
    if out:
        return out
    fixed = record["registration"]
    if unproven := sorted(set(slots) - set(fixed["guidance"])):
        out.append(f"the record has no runs for {', '.join(unproven)}")
    if first := _first_file(root, persona, slots, base_show):
        out += [
            f"first file for {', '.join(first)}: the record's {k} is not this tree's" for k in facts if fixed[k] != facts[k]
        ]
    return out


def _line(persona: str, check: Callable[[], list[str]]) -> list[str]:
    try:
        problems = check()
    except (ValueError, OSError, KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
        problems = [f"{type(exc).__name__}: {exc}"]
    return [f"guidance evidence: {persona}: {'; '.join(problems)}"] if problems else []


def evidence_failures(root: Path, persona: str, base_show: BaseShow) -> list[str]:
    """One line starting "guidance evidence: <persona>:" that joins every problem with the record, or none; never raises.

    base_show(root, path) gives a file's text at the merge-base with main, or None; an unreadable base counts as a first file.
    """
    return _line(persona, lambda: _failures(root, persona, base_show))
