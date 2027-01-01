"""Make a closing list from stored recs, and say which of its recs may close after the review (recommendation-relevance.yaml
closing_lists.procedure).

    bin/venv-python -m scripts.closing_list make --date 2027-01-04 --rec rec-12=done --rec rec-13=duplicate:rec-9
    bin/venv-python -m scripts.closing_list ready --list <file> --change <its change id> --approval <approving review>

make reads each rec and refuses the whole list, writing nothing, when one may not stand on it. ready reads each rec again and
only prints; closing a rec stays with the portal and the operator's approval. It takes the answers from the verdict App's own
check on the list's pull request, never from its caller (Decision 271).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

from scripts import paths
from scripts.closing_list import document, private
from scripts.persona_contracts import findings_read
from scripts.personas import resolve_pr
from scripts.session import merge_checks
from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader

CHECK_LINE = re.compile(r"^<!-- persona-verdict-answers v1 (\{.*\}) -->$", re.MULTILINE)
CHECK = merge_checks.persona_check_name("closing_list_reviewer")


class Refused(ValueError):
    """Nothing was written."""


def _claims(pairs: list[str]) -> dict[str, tuple[str, str | None]]:
    out: dict[str, tuple[str, str | None]] = {}
    for pair in pairs:
        rec, _, claim = pair.partition("=")
        kind, _, other = claim.partition(":")
        if rec in out:
            raise Refused(f"{rec} is named twice")
        out[rec] = (kind, other or None)
    return out


def _read(reader: Any, ids: list[str]) -> dict[str, dict[str, Any]]:
    rows, missing = fetch_recs_by_ids(reader, ids)
    if missing:
        raise Refused(f"the warehouse holds no {', '.join(missing)}")
    return {r["id"]: r for r in rows}


def _stored(row: dict[str, Any], keys: tuple[str, ...]) -> dict[str, str]:
    return {k: str(row.get(k) or "") for k in keys}


def make(day: str, claims: dict[str, tuple[str, str | None]], reader: Any) -> str:
    """The list's text, or Refused naming every rec that may not stand on it."""
    others = [o for _, o in claims.values() if o]
    rows = _read(reader, [*claims, *others])
    out, refused = [], []
    for rec, (claim, other) in claims.items():
        row = rows[rec]
        entry: dict[str, Any] = {"id": rec, "claim": claim, **_stored(row, document.STORED)}
        if other:
            entry["other"] = _stored(rows[other], document.OTHER)
        why = document.kept_off(
            entry, list(row.get("tags") or []), tuple(rows[other].get("tags") or ()) if other else ()
        ) + private.held(entry)
        if row.get("status") != document.rules()["open_status"]:
            why.append(f"its status is {row.get('status')}")
        refused += [f"{rec}: {w}" for w in why]
        out.append(entry)
    if refused:
        raise Refused("; ".join(refused))
    text = document.dump(day, out)
    try:
        document.parse(text, day)
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    return text


def check_text(change: int) -> str:
    """The text of the check that decides the last head of pull request *change*, posted there by the verdict App."""
    repo, token = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO), os.environ.get("GH_TOKEN")
    head = resolve_pr.get_json(f"/repos/{repo}/pulls/{change}", token)["head"]["sha"]
    listed = resolve_pr.get_json(f"/repos/{repo}/commits/{head}/check-runs?check_name={CHECK}&filter=all&per_page=100", token)
    app = findings_read.verdict_app_id()
    mine: list[dict[str, Any]] = [r for r in listed["check_runs"] if (r.get("app") or {}).get("id") == app]
    stands: Any = merge_checks.standing(mine)
    if stands is None or stands.get("conclusion") != "success":
        raise Refused(f"pull request {change} has no passed {CHECK} check from the verdict App at its last head")
    return str((stands.get("output") or {}).get("text") or "")


def answers_in(shown: str, rel: str) -> dict[str, str]:
    found = CHECK_LINE.findall(shown)
    record = json.loads(found[0]) if len(found) == 1 else {}
    if record.get("list") != rel:
        raise Refused(f"the check text holds no answers for {rel}")
    return dict(record["answers"])


def ready(doc: dict[str, Any], answers: dict[str, str], approval: str, reader: Any) -> tuple[list[str], list[str]]:
    """(a close command per rec that may close now, a line per listed rec that stays open)."""
    closable = [r for r in doc["recs"] if answers.get(r["id"]) == "close"]
    kept = [f"{r['id']}: {answers.get(r['id'], 'not judged')}" for r in doc["recs"] if r not in closable]
    others = [r["other"]["id"] for r in closable if "other" in r]
    rows = _read(reader, [*(r["id"] for r in closable), *others]) if closable else {}
    commands, claims = [], document.rules()["shape"]["claims"]
    for listed in closable:
        rec, row = listed["id"], rows[listed["id"]]
        now = _stored(row, document.STORED)
        changed = [k for k in document.STORED if now[k] != listed[k]]
        why = document.kept_off(listed, list(row.get("tags") or []))
        if row.get("status") != document.rules()["open_status"]:
            why.append(f"its status is {row.get('status')}")
        other = listed.get("other")
        if other and _stored(rows[other["id"]], document.OTHER) != other:
            why.append(f"{other['id']} changed since the list was made")
        if changed:
            why.append(f"its {', '.join(changed)} changed since the list was made")
        if why:
            kept.append(f"{rec}: {'; '.join(why)}")
            continue
        claim, closes_as = listed["claim"], claims[listed["claim"]]["closes_as"]
        words = [
            *(sys.executable, "-m", "scripts.ops_data_portal", "--update-rec", rec),
            *("--status", closes_as["status"], "--closure-verdict", closes_as["verdict"]),
            *("--closure-approval-ref", approval, "--resolution", f"{claim} per closing list {doc['date']}"),
        ]
        commands.append(shlex.join(words))
    return commands, kept


def main(argv: list[str] | None = None, reader: Any = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.closing_list")
    verbs = parser.add_subparsers(dest="verb", required=True)
    making = verbs.add_parser("make")
    making.add_argument("--date", required=True)
    making.add_argument("--rec", action="append", required=True, metavar="rec-N=claim[:rec-M]")
    closing = verbs.add_parser("ready")
    closing.add_argument("--list", required=True, dest="list_rel")
    closing.add_argument("--change", required=True, type=int)
    closing.add_argument("--approval", required=True)
    args = parser.parse_args(argv)
    root = paths.current().project_root
    reader = reader or make_reader()
    try:
        if args.verb == "make":
            target = root / document.folder() / f"{args.date}.yaml"
            if target.exists():
                raise Refused(f"{target.name} exists already")
            text = make(args.date, _claims(args.rec), reader)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            print(f"wrote {document.folder()}{target.name}")
            return 0
        doc = document.parse((root / args.list_rel).read_text(encoding="utf-8"), Path(args.list_rel).stem)
        found = answers_in(check_text(args.change), args.list_rel)
        commands, kept = ready(doc, found, args.approval, reader)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1
    print(
        "\n".join([*commands, *(f"stays open: {line}" for line in kept), f"{len(commands)} to close, {len(kept)} stay open"])
    )
    return 0
