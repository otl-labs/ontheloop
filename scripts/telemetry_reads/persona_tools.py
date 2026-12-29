"""The `telemetry_content persona --tool NAME` filter: keep the listed runs that called one tool.

It reads persona_tool_calls_window (tool-call metadata, no transcript text) over the listing's windows and grades nothing
(Decision 231). A run whose producer did not record tool calls, or that the tool read did not return, is counted apart and is
never reported as not having called the tool.
"""

from __future__ import annotations

import argparse
import io
import sys
from datetime import date
from typing import Any, Callable, TextIO

from scripts.telemetry_reads.persona_listing import _Persona, print_list, registry_key
from scripts.telemetry_usage import _Reads, windows

NAMES_SHOWN = 20
NOT_RECORDED_NOTE = (
    'not_recorded: the producer did not record tool calls for these runs; they were not searched and are not "did not call"'
)

Listing = Callable[[list[dict[str, Any]], TextIO], None]


def _key(row: dict[str, Any]) -> tuple[Any, Any]:
    return row["session_id"], row["agent_run_id"]


def _tool_reads(args: argparse.Namespace, lister: Any, rows: list[dict[str, Any]]) -> dict[tuple[Any, Any], dict[str, Any]]:
    reads = _Reads(_Persona(lister, registry_key(args.persona)), "persona_tool_calls_window", sys.stderr)
    if args.pr is None:
        spans = windows(args.from_day, args.to_day)
    else:  # one UTC day per call, as the --pr listing reads
        days = sorted({date.fromisoformat(str(r["session_started_at"])[:10]) for r in rows})
        spans = [(day, day) for day in days]
    for first, last in spans:
        reads.read(first, last)
    return {_key(r): r for r in reads.rows}


def _with_calls(suffixes: list[str]) -> Listing:
    def listing(rows: list[dict[str, Any]], out: TextIO) -> None:
        buffer = io.StringIO()
        print_list(rows, buffer)
        *lines, totals = buffer.getvalue().splitlines()
        for line, suffix in zip(lines, suffixes, strict=True):
            print(line + suffix, file=out)
        print(totals, file=out)

    return listing


def filter_by_tool(
    args: argparse.Namespace, lister: Any, rows: list[dict[str, Any]], out: TextIO
) -> tuple[list[dict[str, Any]], Listing]:
    """The runs that called args.tool and the list printer for them, after printing the coverage line to out."""
    found = _tool_reads(args, lister, rows)
    matched: list[dict[str, Any]] = []
    suffixes: list[str] = []
    seen: set[str] = set()
    without = unrecorded = unread = 0
    for row in rows:
        tools = found.get(_key(row))
        if tools is None:
            unread += 1
        elif not tools["tool_calls_recorded"]:
            unrecorded += 1
        else:
            entries = {e["tool_name"]: e for e in tools["tool_counts"]}
            seen.update(name for name in entries if name is not None)
            entry = entries.get(args.tool)
            if entry is None:
                without += 1
            else:
                matched.append(row)
                suffixes.append(f" tool={args.tool} tool_calls={entry['call_count']} tool_errors={entry['error_count']}")
    print(
        f"tool {args.tool}: matched={len(matched)} recorded_without={without} not_recorded={unrecorded} unread={unread}",
        file=out,
    )
    if unrecorded:
        print(NOT_RECORDED_NOTE, file=out)
    if not matched:
        names = sorted(seen)
        more = f" (+{len(names) - NAMES_SHOWN} more)" if len(names) > NAMES_SHOWN else ""
        print(f"tool names seen: {', '.join(names[:NAMES_SHOWN]) or 'none'}{more}", file=out)
    return matched, _with_calls(suffixes)
