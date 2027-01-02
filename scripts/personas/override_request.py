"""Print the command that asks the operator to override the verdict standing on a pull request's head; it only reads.

Refuses unless the head holds a verdict an override can cover and an open recommendation tagged critic-override names that
commit: an override is break glass, and its own review is filed before it is asked for (rec-6673).
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
from typing import Any

from ontheloop.paths import current
from scripts.personas import override
from scripts.session import merge_checks

REVIEW_TAG = "critic-override"


def _recs(rec_id: str) -> list[dict[str, Any]]:
    from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader  # noqa: PLC0415

    return fetch_recs_by_ids(make_reader(), [rec_id])[0]


def check_review(rec_id: str, head: str) -> None:
    rows = _recs(rec_id) if override.REVIEW_RE.fullmatch(rec_id) else []
    tags = rows[0].get("tags") if rows else None
    if not rows or rows[0].get("status") != "open" or not isinstance(tags, list) or REVIEW_TAG not in tags:
        raise override.Refused(f"{rec_id} is not an open recommendation tagged {REVIEW_TAG}")
    if head[:8] not in str(rows[0].get("context") or ""):
        raise override.Refused(f"{rec_id} does not name commit {head[:8]}, and each override needs its own review")


def request(repo: str, token: str | None, pr: int, route: str, review: str) -> dict[str, str]:
    """The dispatch inputs for the verdict that stands on the pull request's head."""
    pull = override._get(f"/repos/{repo}/pulls/{pr}", token)
    head = str(((pull.get("head") if isinstance(pull, dict) else None) or {}).get("sha") or "")
    if not override.SHA_RE.fullmatch(head):
        raise override.Refused("the pull request's head is unreadable")
    check_review(review, head)
    name = urllib.parse.quote(merge_checks.persona_check_name(route), safe="")
    listed = override._get(f"/repos/{repo}/commits/{head}/check-runs?check_name={name}&filter=all&per_page=100", token)
    rows = listed.get("check_runs") if isinstance(listed, dict) else None
    verdict_app = override.app_id(current().project_root)
    held = merge_checks.standing(r for r in rows or [] if (r.get("app") or {}).get("id") == verdict_app)
    if held is None:
        raise override.Refused("the head has no such verdict check")
    if held.get("conclusion") != "failure":
        raise override.Refused("the verdict check on the head is not failing")
    rec, _text = override.origin(repo, token, head, route, int(str(held["id"])))
    if rec["verdict"] not in override.OVERRIDABLE_VERDICTS or not rec["blocking_ids"]:
        raise override.Refused("the record holds no overridable verdict")
    digest = override.ids_digest(rec["blocking_ids"])
    fields = {"pr": str(pr), "head_sha": head, "route": route, "check_run_id": str(held["id"])}
    return {**fields, "ids_digest": digest, "review_rec": review}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--route", required=True)
    parser.add_argument("--review", required=True, help="the open recommendation that says why, rec-NNNN")
    args = parser.parse_args(argv)
    try:
        fields = request(args.repo, os.environ.get("GH_TOKEN"), args.pr, args.route, args.review)
    except override.Refused as exc:
        print(f"PERSONA-OVERRIDE refused: {exc}")
        return 1
    inputs = " ".join(f"-f 'inputs[{key}]={value}'" for key, value in fields.items())
    print(f"gh api -X POST repos/{args.repo}/actions/workflows/{override.OVERRIDE_FILE}/dispatches -f ref=main {inputs}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
