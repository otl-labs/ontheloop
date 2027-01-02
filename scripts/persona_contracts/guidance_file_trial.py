"""Record live runs of a reviewer on planted defects, with and without its guidance files (rec-5694).

Usage: python -m scripts.persona_contracts.guidance_file_trial register --persona P --cases FILE --not-covered TEXT [...]
       python -m scripts.persona_contracts.guidance_file_trial inputs --persona P --cases FILE --out DIR
       python -m scripts.persona_contracts.guidance_file_trial add --persona P --cases FILE --case ID --arm ARM RUN_DIR
register writes the record's registration before any run, and keeps the runs of a count it ends under earlier. inputs writes
the input each run is started with. add grades one scripts.personas.local_run folder and records it, a wrong answer and a run
without a verdict included; it refuses a run made on another input, prompt or guidance than the registered one. The case file
stays outside this public repository (Decision 231 cl.3): a list of {id, class, names, input}, where input is the reviewer's
whole input without its guidance slots and names are strings a right finding holds. No network and no model call.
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
from scripts.persona_contracts import guidance_file_evidence as evidence
from scripts.personas import execute, guidance
from src.persona_backends.events import canonical_json, input_sha256

_CASE = {"id", "class", "names", "input"}


def _sha(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def load_cases(path: Path, slots: list[str]) -> list[dict[str, Any]]:
    """The case file; a ValueError counts the malformed cases and never prints one, as a case stays private."""
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))
    bad = sum(
        not isinstance(c, dict)
        or set(c) != _CASE
        or not re.fullmatch(r"[a-z][0-9]+", str(c["id"]))
        or not c["names"]
        or not all(isinstance(n, str) and n.strip() for n in c["names"])
        or bool(set(slots) & set(c["input"]))
        for c in cases
    )
    if bad or len({c["id"] for c in cases}) != len(cases):
        raise ValueError(f"{bad} cases are malformed, or two share an id")
    return cases


def persona_input(root: Path, persona: str, case: dict[str, Any], arm: str) -> dict[str, Any]:
    """The case's input with each slot filled from its file, or empty for a run without guidance."""
    slots = execute.guidance_slots(root, persona)
    values = guidance.fill(root, persona, slots) if arm == "with" else dict.fromkeys(slots, "")
    return {**case["input"], **values}


def _forcing(cond: dict[str, Any], answer: dict[str, Any]) -> list[Any]:
    """The elements of the answer that make a verdict_consistency condition hold."""
    node: Any = answer
    for step in cond["array"].split("."):
        node = node.get(step) if isinstance(node, dict) else None
    items = node if isinstance(node, list) else []
    return [e for e in items if "field" not in cond or (isinstance(e, dict) and e.get(cond["field"]) in cond["in"])]


def grade(rule: dict[str, Any], names: list[str], answer: dict[str, Any]) -> str:
    """right when the answer gives the contract's strictest verdict and an element that forces it holds one of the names."""
    if answer.get("outcome") != "success":
        return "no_verdict"
    strictest = rule["cases"][0]
    if answer.get("verdict") != strictest["verdict"]:
        return "missed"
    said = [json.dumps(e, ensure_ascii=False) for cond in strictest["any"] for e in _forcing(cond, answer)]
    return "right" if any(json.dumps(n, ensure_ascii=False)[1:-1] in text for n in names for text in said) else "unnamed"


def registration(root: Path, persona: str, cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **evidence.tree_facts(root, persona),
        "cases": {c["id"]: c["class"] for c in cases},
        "cases_sha256": _sha(cases),
    }


def run_row(root: Path, persona: str, case: dict[str, Any], arm: str, out: Path) -> dict[str, Any]:
    """One local_run folder as a graded row; a ValueError when it is not a run of this case, arm and reviewer."""
    events = json.loads((out / "events.json").read_text(encoding="utf-8"))
    answer = json.loads((out / "result.json").read_text(encoding="utf-8")) or {"outcome": "aborted"}
    head, facts = events["header"], evidence.tree_facts(root, persona)
    if head["persona"] != persona or head["input_sha256"] != input_sha256(persona_input(root, persona, case, arm)):
        raise ValueError(f"{case['id']}: the run judged another input than this case {arm} guidance")
    if any(head[key] != facts[key] for key in ("contract_version", "rendered_prompt_sha256")):
        raise ValueError(f"{case['id']}: the run used another prompt than this tree's")
    served = {turn["record"]["model"] for turn in events["turns"] if turn["record"]}
    if len(served) != 1:
        raise ValueError(f"{case['id']}: the run was served by {len(served)} models, not one")
    contract = yaml.safe_load((root / execute.CONTRACTS / f"{persona}.yaml").read_text(encoding="utf-8"))
    return {
        "case": case["id"],
        "arm": arm,
        "run_id": json.loads((out / "host_run.json").read_text(encoding="utf-8"))["host"]["run_id"],
        "model": served.pop(),
        "answer_sha256": _sha(answer),
        "grade": grade(contract["verdict_consistency"], case["names"], answer),
    }


def dump(record: dict[str, Any]) -> str:
    """The record as YAML, each hash and run id marked for the secret scan."""
    text = yaml.safe_dump(record, sort_keys=False, width=200, allow_unicode=True)
    return re.sub(r"(?m)(: '?[0-9a-f]{32,}'?)$", r"\1  # pragma: allowlist secret", text)


def register(root: Path, persona: str, cases: list[dict[str, Any]], not_covered: list[str]) -> None:
    """Start a count. The runs of the count it ends stay in the record, under earlier (Decision 231)."""
    path = evidence.record_path(root, persona)
    old = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {"runs": [], "earlier": []}
    ended = [{"registration": old["registration"], "runs": old["runs"]}] if old["runs"] else []
    record = {"registration": registration(root, persona, cases), "not_covered": not_covered, "runs": []}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump({**record, "earlier": old["earlier"] + ended}), encoding="utf-8")


def add(root: Path, persona: str, cases: list[dict[str, Any]], case_id: str, arm: str, out: Path) -> str:
    path = evidence.record_path(root, persona)
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    if registration(root, persona, cases) != record["registration"]:
        raise ValueError("the prompt, the guidance or the cases changed since the registration: the count starts again")
    row = run_row(root, persona, next(c for c in cases if c["id"] == case_id), arm, out)
    record["runs"].append(row)
    path.write_text(dump(record), encoding="utf-8")
    return f"{case_id} {arm} guidance: {row['grade']} recorded"


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    root = root if root is not None else current().project_root
    parser = argparse.ArgumentParser(prog="guidance_file_trial")
    parser.add_argument("command", choices=["register", "inputs", "add"])
    parser.add_argument("run", nargs="?", type=Path)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--not-covered", nargs="+", default=[])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--case")
    parser.add_argument("--arm", choices=sorted(evidence.RUNS))
    args = parser.parse_args(argv)
    cases = load_cases(args.cases, execute.guidance_slots(root, args.persona))
    if args.command == "register":
        register(root, args.persona, cases, args.not_covered)
    elif args.command == "inputs":
        for case in cases:
            for arm in evidence.RUNS:
                text = json.dumps(persona_input(root, args.persona, case, arm), ensure_ascii=False)
                (args.out / f"{case['id']}-{arm}.json").write_text(text, encoding="utf-8")
    else:
        print(add(root, args.persona, cases, args.case, args.arm, args.run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
