"""The persona listing behind `telemetry_content persona`: day windows, or one pull request's Actions runs (--pr).

It lists and counts; it reads no transcript text and grades nothing (Decision 231).
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, TextIO

from scripts.persona_contracts.schema import load_index
from scripts.telemetry_usage import _Reads, windows

IN_SESSION_NOTE = "in-session runs are not tied to a pull request and are not listed"


class PrLookupFailed(RuntimeError):
    """A pull request could not be resolved to its runs; the message is one fixed class word."""


class _Persona:
    """The telemetry reader with the persona parameter bound, so the windowed read helper serves persona_runs_window."""

    def __init__(self, lister: Any, persona: str) -> None:
        self.lister, self.persona = lister, persona

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        return self.lister.named(verb, persona=self.persona, **params)


def registry_key(persona: str) -> str:
    """A persona id of executor-personas.yaml as its registry key; anything else unchanged (the reader judges it)."""
    for row in load_index().personas:
        if row.persona == persona:
            return row.registry_key
    return persona


def flag_error(args: argparse.Namespace) -> str | None:
    """The usage error of a persona command's flags, or None."""
    if args.pr is None:
        return None if args.from_day and args.to_day else "--from and --to are required without --pr"
    if (args.from_day is None) != (args.to_day is None):
        return "give both --from and --to, or neither"
    if args.producer == "claude_code":
        return "--pr lists Actions (litellm) runs only; it cannot take --producer claude_code"
    if args.persona == "all":
        return "--pr needs one persona, not all"
    return None


def _ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (r["session_started_at"], r["opened_at"] or "", r["agent_run_id"]))


def persona_runs(args: argparse.Namespace, lister: Any, get: Any, out: TextIO) -> list[dict[str, Any]]:
    """The listed runs; with --pr only the pull request's, after printing its coverage block to out."""
    reads = _Reads(_Persona(lister, registry_key(args.persona)), "persona_runs_window", sys.stderr)
    if args.pr is None:
        for first, last in windows(args.from_day, args.to_day):
            reads.read(first, last)
        return _ordered([r for r in reads.rows if args.producer in (None, r["producer"])])
    found = _resolve(args, get)
    for day in sorted({day for run in found.runs for day in run.days}):
        reads.read(day, day)  # one persona and one UTC day per call: wider windows run the reader out of memory
    ids = {run.run_id for run in found.runs}
    rows = _ordered([r for r in reads.rows if str(r.get("workflow_run_id")) in ids])
    _coverage(args, found, rows, out)
    return rows


def _resolve(args: argparse.Namespace, get: Any) -> Any:
    from scripts.persona_contracts import findings_read
    from scripts.telemetry_reads import pr_runs

    repo = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO)
    try:
        return pr_runs.resolve(get or findings_read._github_get, repo, args.pr, args.from_day, args.to_day)
    except findings_read.ReadError as exc:
        raise PrLookupFailed(str(exc)) from None


def _coverage(args: argparse.Namespace, found: Any, rows: list[dict[str, Any]], out: TextIO) -> None:
    per_run: dict[str, int] = {}
    for row in rows:
        run_id = str(row.get("workflow_run_id"))
        per_run[run_id] = per_run.get(run_id, 0) + 1
    for head in found.heads:
        runs = [run for run in found.runs if run.head == head]
        count = sum(per_run.get(run.run_id, 0) for run in runs)
        print(f"head {head[:12]} runs={len(runs)} rows={count}", file=out)
        if not count:
            for run in runs:
                print(f"  no row: run {run.run_id}/{run.attempt} conclusion={run.conclusion}", file=out)
    print(f"pr {args.pr} heads={len(found.heads)} runs={len(found.runs)} rows={len(rows)}", file=out)
    if args.from_day is not None:
        print(f"runs created outside {args.from_day}..{args.to_day} were not looked for", file=out)
    print(IN_SESSION_NOTE, file=out)


def num(value: Any) -> str:
    return "-" if value is None else str(value)


def _day(row: dict[str, Any]) -> str:
    return str(row["session_started_at"])[:10]


def print_list(rows: list[dict[str, Any]], out: TextIO) -> None:
    for r in rows:
        where = r["host_run_ref"] or r["branch"] or "-"
        print(
            f"{_day(r)} {r['persona']} {r['producer']} {r['model'] or '-'} {r['outcome'] or 'open'} {r['session_id']} {where} "
            f"calls={r['model_call_count']} in={num(r['tokens_input_total'])} out={num(r['tokens_output_total'])} "
            f"rows={r['transcript_row_count']}",
            file=out,
        )
    print_totals(rows, out)


def print_totals(rows: list[dict[str, Any]], out: TextIO) -> None:
    conflicted = sum(1 for r in rows if r["derivation_conflicted"])
    count = sum(r["transcript_row_count"] for r in rows)
    print(f"totals runs={len(rows)} transcript_rows={count} conflicted={conflicted}", file=out)


def print_counts(rows: list[dict[str, Any]], out: TextIO) -> None:
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((_day(r), r["persona"], r["producer"], r["model"] or "-"), []).append(r)
    for key in sorted(groups):
        group = groups[key]
        per_session = {r["session_id"]: r for r in group}.values()
        tokens = {k: sum(r[f"tokens_{k}_total"] or 0 for r in per_session) for k in ("input", "output")}
        with_rows = sum(1 for r in group if r["transcript_row_count"])
        print(
            f"{' '.join(key)} runs={len(group)} with_transcript={with_rows} in={tokens['input']} out={tokens['output']}",
            file=out,
        )
    print_totals(rows, out)
