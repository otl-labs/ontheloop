"""The one writer of the ``awaiting-proof`` tag (docs/contracts/post-merge-proof.yaml closer.held_tag).

The tag is a projection of main's plan and proof files: a rec bundled by a declared, proof-gated plan whose proof file is
not all PASS carries it. ``reconcile`` rebuilds the whole set from git and writes only the differences; update_rec refuses
to close a rec that carries it (scripts.ops_portal.closure_gate).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scripts import paths
from scripts.checks.verification import proof_file
from scripts.contract_rules import parse_yaml
from scripts.ops_portal.closure_gate import AWAITING_PROOF_TAG, bound_statuses
from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader

_NEEDLES = ("after_merge_due_days", "implementation_declared: true")
_BATCH = 50
_PAGE = 100
_LIVE = "open,failed"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _fail(message: str) -> int:
    print(f"FAIL awaiting-proof: {message}", file=sys.stderr)
    return 1


def awaiting_recs(root: Path, sha: str) -> dict[str, list[tuple[str, list[int]]]]:
    """rec id -> [(plan slug, unproven steps)] for every declared, proof-gated, not-all-PASS plan at sha.

    A git error or an unparseable matched plan raises; an unreadable proof file counts as not passed.
    """
    needles = [arg for needle in _NEEDLES for arg in ("-e", needle)]
    scan = _git(root, "grep", "-l", "--all-match", *needles, sha, "--", f"{paths.role_rel('plans')}PLAN-*.yaml")
    if scan.returncode not in (0, 1):
        raise RuntimeError(f"git grep over the plans at {sha} failed: {scan.stderr.strip()}")
    found: dict[str, list[tuple[str, list[int]]]] = {}
    for line in scan.stdout.splitlines():
        rel = line.split(":", 1)[-1]
        shown = _git(root, "show", f"{sha}:{rel}")
        if shown.returncode != 0:
            raise RuntimeError(f"cannot read {rel} at {sha}: {shown.stderr.strip()}")
        plan = parse_yaml(shown.stdout)
        if not isinstance(plan, dict):
            raise RuntimeError(f"{rel} at {sha} is not a mapping")
        if plan.get("implementation_declared") is not True or not proof_file.is_proof_gated(plan):
            continue
        slug = Path(rel).stem.removeprefix("PLAN-")
        gated = proof_file.gated_steps(plan)
        proof, error = proof_file.load_at(root, sha, slug)
        if not error and proof_file.all_pass(proof, gated):
            continue
        rows = (proof or {}).get("rows")
        passed = {
            r.get("step")
            for r in (rows if isinstance(rows, list) else [])
            if isinstance(r, dict) and r.get("result") == "PASS"
        }
        unproven = [step for step in gated if error or step not in passed]
        for rec_id in plan.get("bundled_recommendations") or []:
            found.setdefault(str(rec_id), []).append((slug, unproven))
    return found


def _derive(root: Path) -> tuple[str, dict[str, list[tuple[str, list[int]]]]]:
    """(main's tip sha, the awaiting set there). Read at the fetched tip, whatever the caller has checked out."""
    fetched = _git(root, "fetch", "-q", "origin", "main")
    if fetched.returncode != 0:
        raise RuntimeError(f"git fetch origin main failed: {fetched.stderr.strip()}")
    tip = _git(root, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    if tip.returncode != 0:
        raise RuntimeError(f"cannot resolve FETCH_HEAD: {tip.stderr.strip()}")
    sha = tip.stdout.strip()
    return sha, awaiting_recs(root, sha)


def _rows_by_id(reader: Any, ids: Sequence[str]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for start in range(0, len(ids), _BATCH):
        found, _missing = fetch_recs_by_ids(reader, ids[start : start + _BATCH])
        rows.update({r["id"]: r for r in found})
    return rows


def _holders(reader: Any) -> list[str]:
    rows = reader.named(
        "recs_by_tag",
        tag=AWAITING_PROOF_TAG,
        status=_LIVE,
        since_ts="",
        priority="",
        source="",
        before="",
        max_rows=str(_PAGE),
    )
    if rows and rows[0]["total"] > len(rows):
        raise RuntimeError(f"recs_by_tag {AWAITING_PROOF_TAG}: {rows[0]['total']} holders, only {len(rows)} returned")
    return [r["id"] for r in rows]


def _wanted_tags(row: dict, awaiting: bool) -> list[str] | None:
    """The tags to write, or None when the row already agrees or is in a bound status (never written)."""
    tags = list(row.get("tags") or [])
    if row.get("status") in bound_statuses() or (AWAITING_PROOF_TAG in tags) == awaiting:
        return None
    return [*tags, AWAITING_PROOF_TAG] if awaiting else [t for t in tags if t != AWAITING_PROOF_TAG]


def _plan_changes(root: Path) -> tuple[str, dict[str, list[tuple[str, list[int]]]], Any, dict[str, bool], list[str], int]:
    """(sha, awaiting set, reader, rec id -> wanted state for the differences, ids with no row, unchanged count)."""
    sha, awaiting = _derive(root)
    reader = make_reader()
    holders = _holders(reader)
    rows = _rows_by_id(reader, sorted({*awaiting, *holders}))
    missing = sorted(set(awaiting) - set(rows))
    changes: dict[str, bool] = {}
    unchanged = 0
    for rec_id in sorted(set(rows)):
        wanted = rec_id in awaiting
        if _wanted_tags(rows[rec_id], wanted) is None:
            unchanged += 1
        else:
            changes[rec_id] = wanted
    return sha, awaiting, reader, changes, missing, unchanged


def reconcile(root: Path) -> int:
    """Make the tag agree with main's plans and proof files. Never raises; 1 when anything could not be read or written."""
    try:
        from scripts.ops_data_portal import update_rec  # noqa: PLC0415

        sha, awaiting, reader, changes, missing, unchanged = _plan_changes(root)
    except Exception as exc:  # noqa: BLE001 -- named and exit 1; the trailer closes still run
        return _fail(f"nothing written: {type(exc).__name__}: {exc}")
    failed = 0
    for rec_id in missing:
        failed += _fail(f"{rec_id}: a plan bundles it but the reader returns no row")
    stamped = cleared = 0
    for rec_id, wanted in changes.items():
        try:
            row = _rows_by_id(reader, [rec_id]).get(rec_id)
            if row is None:
                raise RuntimeError("the reader returns no row")
            tags = _wanted_tags(row, wanted)
            if tags is None:
                unchanged += 1
                continue
            update_rec(rec_id, {"tags": tags})
        except Exception as exc:  # noqa: BLE001 -- the other writes go on
            failed += _fail(f"{rec_id}: {type(exc).__name__}: {exc}")
            continue
        stamped += wanted
        cleared += not wanted
        print(f"awaiting-proof: {'stamped' if wanted else 'cleared'} {rec_id}")
    print(
        f"awaiting-proof summary sha={sha} awaiting={len(awaiting)} stamped={stamped} cleared={cleared} "
        f"unchanged={unchanged} failed={failed}"
    )
    return 1 if failed else 0


def check(root: Path) -> int:
    """Print what reconcile would change, write nothing; 1 on any difference or on anything unreadable."""
    try:
        sha, awaiting, _reader, changes, missing, unchanged = _plan_changes(root)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"{type(exc).__name__}: {exc}")
    for rec_id, wanted in changes.items():
        print(f"awaiting-proof: would {'stamp' if wanted else 'clear'} {rec_id}")
    for rec_id in missing:
        _fail(f"{rec_id}: a plan bundles it but the reader returns no row")
    print(f"awaiting-proof check sha={sha} awaiting={len(awaiting)} differences={len(changes)} unchanged={unchanged}")
    return 1 if changes or missing else 0


def list_awaiting(root: Path) -> int:
    """Print every awaiting rec with its plans and unproven steps (git only)."""
    try:
        sha, awaiting = _derive(root)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"{type(exc).__name__}: {exc}")
    for rec_id in sorted(awaiting):
        plans = "; ".join(f"{slug} steps {','.join(map(str, steps))}" for slug, steps in awaiting[rec_id])
        print(f"{rec_id}: {plans}")
    print(f"awaiting-proof list sha={sha} awaiting={len(awaiting)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.ops_portal.awaiting_proof_tag")
    parser.add_argument("verb", choices=("list", "check", "reconcile"))
    args = parser.parse_args(argv)
    handler = {"list": list_awaiting, "check": check, "reconcile": reconcile}[args.verb]
    return handler(paths.current().project_root)


if __name__ == "__main__":
    raise SystemExit(main())
