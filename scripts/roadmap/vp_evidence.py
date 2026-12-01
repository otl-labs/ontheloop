"""Derive the pre-merge evidence set and the PR-body pending block from a plan's after_merge marks (rec-5855)."""

from __future__ import annotations

import argparse
import sys

from scripts.roadmap.plan_document import PlanDocument, load

PENDING_HEADING = "## Post-merge verification"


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
