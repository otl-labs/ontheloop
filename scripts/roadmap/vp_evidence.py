"""Derive the pre-merge evidence set and the PR-body pending block from a plan's after_merge marks (rec-5855)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import role_rel
from scripts.roadmap.plan_document import PlanDocument, load

PENDING_HEADING = "## Post-merge verification"


def exempt_rel() -> str:
    return role_rel("due_days_exempt")


_Pairs = tuple[tuple[str, int], ...]


def after_merge_steps(doc: PlanDocument) -> list[int]:
    return [s.step for s in doc.verification_plan if s.after_merge]


def pre_merge_post_deploy_steps(doc: PlanDocument) -> list[int]:
    if doc.verification_tier != "V3":
        return []
    return [s.step for s in doc.verification_plan if s.phase == "post-deploy" and not s.after_merge]


def pending_block(doc: PlanDocument) -> str:
    steps = after_merge_steps(doc)
    if not steps:
        return ""
    return "\n".join([PENDING_HEADING, *(f"step {n} | after_merge | pending" for n in steps)])


def parse_exempt(text: str) -> _Pairs:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"{exempt_rel()}: not valid YAML: {exc}") from exc
    rows = data.get("exempt") if isinstance(data, dict) and set(data) == {"exempt"} else None
    if not isinstance(rows, list):
        raise ValueError(f"{exempt_rel()}: must be a mapping whose only key is 'exempt', a list")
    pairs: list[tuple[str, int]] = []
    for row in rows:
        ok = isinstance(row, dict) and set(row) == {"slug", "step"}
        if not (ok and isinstance(row["slug"], str) and row["slug"] and type(row["step"]) is int):
            raise ValueError(f"{exempt_rel()}: each row needs exactly slug (non-empty str) and step (int): {row!r}")
        pairs.append((row["slug"], row["step"]))
    if len(set(pairs)) != len(pairs):
        raise ValueError(f"{exempt_rel()}: duplicate (slug, step) pair")
    return tuple(pairs)


def due_days_findings(docs: dict[str, Any], exempt: _Pairs, present_names: set[str]) -> list[str]:
    pinned = set(exempt)
    findings = [
        f"{name}: verification step {s.step} is after_merge but has no after_merge_due_days; add it (1 to 90)"
        for name, doc in docs.items()
        for s in doc.verification_plan
        if s.after_merge and s.after_merge_due_days is None and (doc.slug, s.step) not in pinned
    ]
    by_slug = {doc.slug: doc for doc in docs.values()}
    for slug, step in exempt:
        doc = by_slug.get(slug)
        if f"PLAN-{slug}.yaml" not in present_names:
            stale = True
        elif doc is None:
            continue
        else:
            stale = not any(s.step == step and s.after_merge and s.after_merge_due_days is None for s in doc.verification_plan)
        if stale:
            findings.append(f"due_days_exempt.yaml: {slug} step {step} is stale; remove it from due_days_exempt.yaml")
    return findings


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8")


def exemption_additions(root: Path, base: str) -> list[str]:
    path = root / exempt_rel()
    if not path.is_file():
        return []
    try:
        head = parse_exempt(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return [str(exc)]
    if not head:
        return []
    if _git(root, "cat-file", "-e", f"{base}:{exempt_rel()}").returncode == 0:
        shown = _git(root, "show", f"{base}:{exempt_rel()}")
        try:
            if shown.returncode != 0:
                raise ValueError(f"{exempt_rel()}: git show at the base failed: {shown.stderr.strip()}")
            before = set(parse_exempt(shown.stdout))
        except ValueError as exc:
            return [f"{exc}; the release valve is an operator merge of the repair (Decision 245 cl.3)"]
        return [
            f"due_days_exempt.yaml may only shrink: {slug} step {step} added; add after_merge_due_days to that plan instead"
            for slug, step in head
            if (slug, step) not in before
        ]
    grep = _git(root, "grep", "-q", "due_days_exempt", base, "--", ".", f":(exclude){role_rel('plans')}")
    if grep.returncode == 1:
        return []
    if grep.returncode == 0:
        return [
            (
                "due_days_exempt.yaml is absent at the base path while the base already carries the exemption list; "
                "a relocation needs its own plan"
            )
        ]
    return [f"git grep for the exemption list at the base failed (exit {grep.returncode}): {grep.stderr.strip()}"]


def repo_due_days(
    root: Path, base: str | None, docs: dict[str, Any], present_names: set[str], *, real: bool
) -> tuple[list[str], list[str]]:
    if not real:
        return due_days_findings(docs, (), present_names), []
    path = root / exempt_rel()
    try:
        pins = parse_exempt(path.read_text(encoding="utf-8")) if path.is_file() else ()
    except ValueError as exc:
        return [str(exc)], []
    errors = due_days_findings(docs, pins, present_names)
    if base is not None:
        return errors + exemption_additions(root, base), []
    return errors, ["no merge base resolves, so due_days_exempt.yaml growth is unchecked (rec-5869)"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a plan's post-merge pending block.")
    parser.add_argument("--plan", required=True)
    args = parser.parse_args(argv)
    try:
        doc = load(args.plan)
    except Exception as exc:  # noqa: BLE001 -- any load failure is exit 2, as plan_document.validate_paths treats it
        print(f"error: {exc}", file=sys.stderr)
        return 2
    block = pending_block(doc)
    if block:
        print(block)
    return 0


if __name__ == "__main__":
    sys.exit(main())
