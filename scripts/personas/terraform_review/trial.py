"""The trial of the pull request Terraform plan reviewer: its record, and each way the record misses the agreed pass mark.

Usage: python -m scripts.personas.terraform_review.trial register --cases FILE         print the registration, before any run
       python -m scripts.personas.terraform_review.trial add --cases FILE --case ID DIR  grade and record one local_run folder
       python -m scripts.personas.terraform_review.trial cases                          judge the made-up changes
       python -m scripts.personas.terraform_review.trial all                            judge them and the real changes
Exit 1 with one line for each shortfall. The unseen cases stay outside this public repository (Decision 231 cl.3), so the
record holds their ids, classes and one hash. add refuses a run that was not made on the registered cases, reviewer and
input scripts, so the count starts again when one of them changes. No network and no model call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

from ontheloop.paths import current
from scripts.llm import tier_selection
from scripts.personas.terraform_review import builder, cases
from src.persona_backends.events import canonical_json, input_sha256

RECORD = "tests/fixtures/persona_verdict/terraform_plan_trial.yaml"
SCRIPTS = (
    "scripts/ci/terraform_hcl_lexer.py",
    "scripts/ci/terraform_plan_digest.py",
    "scripts/ci/terraform_plan_policy_rebuild.py",
    "scripts/personas/terraform_review/builder.py",
    "scripts/terraform_apply_guard.py",
)
REAL_CHANGES = 20
MAX_NO_VERDICT_PERCENT = 10
RIGHT, WRONG, STOP = "right", "wrong", "REVISE"
GRADES = ("right", "missed", "unnamed", "stopped", "no_verdict")
REAL_KEYS = {
    "pull_request",
    "head_sha",
    "apply_run",
    "not_counted",
    "advisory",
    "merge_time",
    "advisory_stop",
    "merge_time_stop",
}
NOT_COUNTED = (None, "no_merge_time_review", "reviewed_before_the_start")


def _sha(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _reviewer(version: int, prompt: str, role: str, model: str) -> str:
    return _sha([version, prompt, role, model])


def opaque_ids(unseen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The record is public, so an id is a letter and a number and never says what its case tests."""
    if bad := sum(not re.fullmatch(r"[a-z][0-9]+", case["id"]) for case in unseen):
        raise ValueError(f"{bad} case ids are not a letter and a number")
    return unseen


def registration(unseen: list[dict[str, Any]], root: Path | None = None) -> dict[str, Any]:
    """What a counted run is held to: the unseen cases, the reviewer and the scripts that shape its input."""
    root = root if root is not None else current().project_root
    contract = yaml.safe_load((root / builder.CONTRACT).read_text(encoding="utf-8"))
    provider, config = tier_selection.load(root)
    role = tier_selection.first_role(builder.PERSONA, provider)
    capability = tier_selection.load_capability(root)
    chosen = tier_selection.resolve(
        builder.PERSONA, role, inference_provider=provider, project_configuration=config, capability=capability
    )
    return {
        "cases": {case["id"]: case["class"] for case in unseen},
        "cases_sha256": _sha(unseen),
        "reviewer_sha256": _reviewer(contract["contract_version"], contract["rendered_prompt_sha256"], role, chosen.model),
        "effort": chosen.effort,
        "scripts": {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in SCRIPTS},
    }


def dump(record: dict[str, Any]) -> str:
    """The record as YAML. Its hashes and ids are high-entropy hex, so each such line is marked for the secret scan."""
    text = yaml.safe_dump(record, sort_keys=False, width=200, allow_unicode=True)
    return re.sub(r"(?m)(: '?[0-9a-f]{32,}'?)$", r"\1  # pragma: allowlist secret", text)


def persona_input(case: dict[str, Any]) -> dict[str, Any]:
    return {"change_id": case["id"], "head_sha": "0" * 40, **cases.build(case)}


def run_row(case: dict[str, Any], out: Path) -> dict[str, Any]:
    """One local_run folder, graded, as a record row; a ValueError when the run judged another input than the case's."""
    events = json.loads((out / "events.json").read_text(encoding="utf-8"))
    head, answer = events["header"], json.loads((out / "result.json").read_text(encoding="utf-8")) or {"outcome": "aborted"}
    if head["input_sha256"] != input_sha256(persona_input(case)):
        raise ValueError(f"{case['id']}: the run judged another input than this case")
    calls = {(a["role"], a["model"]) for turn in events["turns"] for a in turn["attempts"]}
    if len(calls) != 1:
        raise ValueError(f"{case['id']}: the run used {len(calls)} models, not one")
    role, model = calls.pop()
    return {
        "case": case["id"],
        "run_id": json.loads((out / "host_run.json").read_text(encoding="utf-8"))["host"]["run_id"],
        "reviewer_sha256": _reviewer(head["contract_version"], head["rendered_prompt_sha256"], role, model),
        "answer_sha256": _sha(answer),
        "grade": cases.grade(case, answer),
    }


def case_shortfalls(record: dict[str, Any], mark: dict[str, int]) -> list[str]:
    """Each way the graded runs of the made-up changes miss the mark."""
    rows, fixed = record["case_runs"], record["registration"]
    unseen = [{"id": case_id, "class": cls} for case_id, cls in fixed["cases"].items()]
    if odd := sorted({row["case"] for row in rows if row["case"] not in fixed["cases"] or row["grade"] not in GRADES}):
        return [f"runs that cannot be read: {', '.join(odd)}"]
    out = [f"{row['case']}: run {row['run_id']} was not made on the registered reviewer"
           for row in rows if row["reviewer_sha256"] != fixed["reviewer_sha256"]]  # fmt: skip
    if len({row["run_id"] for row in rows}) != len(rows):
        out.append("a run is recorded twice")
    return out + cases.shortfalls(mark, unseen, [(row["case"], row["grade"]) for row in rows])


def _misread(row: dict[str, Any]) -> bool:
    if set(row) != REAL_KEYS or type(row["pull_request"]) is not int or row["not_counted"] not in NOT_COUNTED:
        return True
    lanes = (("advisory", ("PROCEED", STOP, "none")), ("merge_time", ("PROCEED", STOP)))
    return row["not_counted"] is None and any(
        row[lane] not in allowed or row[f"{lane}_stop"] not in ((RIGHT, WRONG) if row[lane] == STOP else (None,))
        for lane, allowed in lanes
    )


def real_shortfalls(rows: list[dict[str, Any]]) -> list[str]:
    """Each way the real changes miss the mark. The record lists every merge from the start on, in merge order; the first
    REAL_CHANGES that both reviewers could judge count, and it ends there, so nobody picks when to stop."""
    if bad := [str(row.get("pull_request")) for row in rows if _misread(row)]:
        return [f"rows that cannot be read: {', '.join(bad)}"]
    out = []
    if len({row["pull_request"] for row in rows}) != len(rows):
        out.append("a pull request is recorded twice")
    if rows and rows[-1]["not_counted"]:
        out.append("the record runs past the last change that counts")
    rows = [row for row in rows if row["not_counted"] is None]
    if len(rows) != REAL_CHANGES:
        out.append(f"{len(rows)} real changes count, not {REAL_CHANGES}")
    silent = sum(row["advisory"] == "none" for row in rows)
    if silent * 100 > len(rows) * MAX_NO_VERDICT_PERCENT:
        out.append(f"{silent} of {len(rows)} real changes ended without a verdict")
    out += [
        f"pull request {row['pull_request']}: the merge-time reviewer's right stop was missed"
        for row in rows
        if row["merge_time_stop"] == RIGHT and row["advisory"] != STOP
    ]
    wrong = {lane: sum(row[f"{lane}_stop"] == WRONG for row in rows) for lane in ("advisory", "merge_time")}
    if wrong["advisory"] > wrong["merge_time"]:
        out.append(f"{wrong['advisory']} wrong stops, against the merge-time reviewer's {wrong['merge_time']}")
    return out


def _record(path: Path | None) -> Path:
    return path if path is not None else current().project_root / RECORD


def judge(part: str, record_path: Path | None = None) -> list[str]:
    record = yaml.safe_load(_record(record_path).read_text(encoding="utf-8"))
    out = case_shortfalls(record, cases.load()[0])
    return out + (real_shortfalls(record["real_changes"]) if part == "all" else [])


def _add(case_path: Path, case_id: str, folder: Path, record_path: Path | None = None) -> str:
    target = _record(record_path)
    record, (_, case_list) = yaml.safe_load(target.read_text(encoding="utf-8")), cases.load(case_path)
    if registration(case_list) != record["registration"]:
        raise ValueError("the reviewer, its input scripts or the cases changed since the registration: the count starts again")
    row = run_row(next(case for case in case_list if case["id"] == case_id), folder)
    if row["reviewer_sha256"] != record["registration"]["reviewer_sha256"]:
        raise ValueError(f"{case_id}: the run was not made on the registered reviewer")
    record["case_runs"].append(row)
    target.write_text(dump(record), encoding="utf-8")
    return f"{case_id}: {row['grade']} recorded"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="terraform_review.trial")
    parser.add_argument("command", choices=["register", "add", "cases", "all"])
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--cases", type=Path, default=None)
    parser.add_argument("--case", default="")
    args = parser.parse_args(argv)
    if args.command == "register":
        print(dump({"registration": registration(opaque_ids(cases.load(args.cases)[1]))}), end="")
        return 0
    if args.command == "add":
        print(_add(args.cases, args.case, args.folder))
        return 0
    missed = judge(args.command)
    print("\n".join(missed) or f"{args.command} meet the pass mark")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
