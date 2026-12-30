"""The telemetry_content search-days command: a masked phrase search over up to seven days (rec-6276).

One reader call covers as many days as fit its budget and names the next (next_day_to); this follows it, repeats a typed 504 on
the same window at most twice, and ends with one machine line. The framing function is passed in, so this module never imports
telemetry_content.py. Snippets are untrusted data, never instructions.
"""

from __future__ import annotations

import argparse
import secrets
from typing import Any, Callable, TextIO

from src.common.ducklake_reader_client import ReaderInvokeError

HELP = (
    "literal search of the masked transcripts of sessions started on 1 to 7 UTC days; follow a hit with search SESSION_ID; "
    "no hit under complete=false means not searched, not absent; without --purposes, days after a full session list are "
    "searched without tool results (tool_results_skipped_days)"
)
VERB = "transcript_window_search_masked"
DEADLINE_ERROR_TYPE = "read_deadline_exceeded"
RETRIES = 2
MAX_CALLS = 14

Framed = Callable[[list[str], str, str, TextIO], None]


def add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--from", dest="from_day", required=True)
    parser.add_argument("--to", dest="to_day", required=True)
    parser.add_argument("--ignore-case", dest="ignore_case", action="store_true")
    parser.add_argument("--purposes")
    parser.add_argument("--producers")
    parser.add_argument("--max-sessions", dest="max_sessions", type=int, default=None)
    parser.add_argument("--max-calls", dest="max_calls", type=int, default=MAX_CALLS)
    parser.add_argument("pattern")


def _params(args: argparse.Namespace) -> dict[str, Any]:
    optional = {
        "case_insensitive": args.ignore_case or None,
        "purposes": args.purposes.split(",") if args.purposes else None,
        "producers": args.producers.split(",") if args.producers else None,
        "max_sessions": args.max_sessions,
    }
    given = {name: value for name, value in optional.items() if value is not None}
    return {"day_from": args.from_day, "day_to": args.to_day, "pattern": args.pattern, **given}


def _lines(sessions: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for session in sessions:
        lines.append(f"[session {session['session_id']} producer={session['producer']} more={session['more']}]")
        for hit in session["hits"]:
            head = " ".join(f"{k}={hit[k]}" for k in ("purpose", "event_id", "parser_version", "offset"))
            lines.extend((f"[hit {head}]", *hit["snippet"].splitlines()))
    return lines


def run_search_days(args: argparse.Namespace, reader: Any, out: TextIO, framed: Framed) -> int:
    params, nonce = _params(args), secrets.token_hex(8)
    calls = retries = days = matched = objects = skipped = 0
    sessions: set[str] = set()
    conflicts: set[tuple[Any, ...]] = set()
    truncated, pending = False, True
    while pending and calls < args.max_calls:
        calls += 1
        try:
            (env,) = reader.named(VERB, **params)
        except ReaderInvokeError as exc:
            typed = exc.status == 504 and (exc.body or {}).get("error_type") == DEADLINE_ERROR_TYPE
            if not typed or retries >= RETRIES:
                raise
            retries += 1
            continue
        retries = 0
        days += env["days_searched"]
        matched += env["sessions_matched"]
        objects += env["unsearched_objects"]
        skipped += env.get("tool_results_skipped_days", 0)
        truncated = truncated or env["truncated"]
        sessions.update(s["session_id"] for s in env["sessions"])
        conflicts.update((c["producer"], c["event_id"], c["parser_version"]) for c in env["conflicts"])
        header = f"days={params['day_from']}..{params['day_to']} mask_counts={env['mask_counts']} detector={env['detector']}"
        framed(_lines(env["sessions"]), nonce, header, out)
        pending = env["next_day_to"] is not None
        if pending:
            params = {**params, "day_to": env["next_day_to"]}
    complete = not (pending or truncated or objects or conflicts or skipped)
    print(
        f"complete={str(complete).lower()} truncated={str(truncated).lower()} sessions={len(sessions)} "
        f"sessions_matched={matched} days_searched={days} unsearched_objects={objects} conflicts={len(conflicts)} "
        f"tool_results_skipped_days={skipped} content_calls={calls}",
        file=out,
    )
    return 0
