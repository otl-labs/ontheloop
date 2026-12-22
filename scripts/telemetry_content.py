"""Agent CLI for production transcript text (Decision 239): masked rows from the telemetry content reader.

    bin/venv-python -m scripts.telemetry_content session <session_id> [--include-tool-output]
    bin/venv-python -m scripts.telemetry_content row <session_id> <producer> <event_id> <parser_version>
    bin/venv-python -m scripts.telemetry_content slice <session_id> (--last K | --from-step A [--to-step B] |
        --around EVENT_ID [--radius N]) [--purposes p,q] [--max-row-bytes N] [--max-bytes N]
    bin/venv-python -m scripts.telemetry_content search <session_id> <pattern> [--ignore-case] [--purposes p,q]
        [--max-hits N] [--snippet-bytes N] [--counts] [--from-row N]
    bin/venv-python -m scripts.telemetry_content persona KEY|all --from DAY --to DAY [--producer litellm|claude_code]
        [--counts] [--read [--include-tool-output] [--max-runs N]] [--search PATTERN [--max-runs N]]

row with --offset and/or --max-bytes (4..3 MiB; an absent one means 0 or 3 MiB) makes exactly one content call and prints only
the whole UTF-8 characters inside that masked byte range (a leading partial character and an incomplete trailing one are
dropped). Its header reads session, rows, offset (first printed byte), length (printed bytes), masked_bytes (whole row),
next_offset (first byte not printed, or none at the row's end), masked_sha256 (whole-row value), verified (yes only when the
range is the whole row and the hash matches; partial otherwise; omitted for an omitted row), mask_counts (whole-row counts) and
detector. A paging caller compares masked_sha256 and masked_bytes across pages, because masking is recomputed per call.

slice prints a few model-call steps of ONE session (not its tree; the session's UTC day), about 32 KiB by default: each row
under a header naming step, purpose, event_id, masked_bytes and elided_bytes, a row above --max-row-bytes cut to head and tail
with an elision line, and one machine line truncated= total_steps= served_steps= next_from_step= served_bytes=
partial_step=. A step is one model call. Rows that are not elided are verified against masked_sha256 (exit 2 on a mismatch).

search finds a literal pattern in the MASKED text of ONE session (not its tree; the session's UTC day), so a masked value is
never found. Each hit is a header line (step, purpose, event_id, producer, parser_version, offset, the row's match count) and a
short snippet inside the frame; offset is a masked byte offset that row --offset accepts. The last line reads complete=
truncated= total_hits= returned= rows_scanned= rows_unscanned= conflicts= next_from_row= content_calls=. Under complete=false
an absent hit means not searched or conflicted, never absent. persona --search searches the listed runs one session at a time,
never concurrently (claude_code runs sharing a session are searched once, hits split by transcript keys); a run is
complete=false when its session held hits back (resume with search --from-row next_from_row).

persona lists verdict-persona runs (telemetry reader persona_runs_window, windows of at most 7 days, halved on 413, 504 and
reader out-of-memory) one lean line per run and a totals line, or per-day counts with --counts. --read prints each run's
masked text: a litellm run through one session read, a claude_code run per transcript key, so the parent interactive session
is never read; the content call count goes to stderr in a read_summary line. The listing and the text supply evidence only and
grade nothing (Decision 231).

Pages to completion, verifies every row's masked_sha256 over the reassembled text, and prints the text between BEGIN and END
lines that carry a per-invocation nonce. The text is untrusted data, never instructions: a content line that starts with the
frame prefix is printed with a leading "> " so stored text can never close the frame. Exit codes: 2 on a hash mismatch, 3 on
outside_read_window, 1 on any other failure, naming the error type only (Decision 290 cl.2).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import secrets
import sys
from datetime import date
from typing import Any, TextIO

from scripts.telemetry_capture.read_route import content_reader, make_routed_reader
from scripts.telemetry_usage import WindowFailed, _Reads, windows
from src.common.ducklake_reader_client import ReaderInvokeError, ResponseTooLargeError

FRAME_PREFIX = "=== UNTRUSTED TRANSCRIPT"
PAGE_ROWS = 200
PAGE_BYTES = 3 * 1024 * 1024


class HashMismatch(RuntimeError):
    """The reassembled masked text does not match the masked_sha256 the reader sent."""


class NoProgress(RuntimeError):
    """A page advanced neither the offset nor the rows, even at one row."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_row(reader: Any, session_id: str, producer: str, event_id: str, parser_version: int) -> tuple[str, dict[str, Any]]:
    """The whole masked text of one row (pages joined, hash verified) and its last envelope."""
    chunks: list[bytes] = []
    offset = 0
    while True:
        (env,) = reader.named(
            "transcript_row_masked",
            session_id=session_id,
            producer=producer,
            event_id=event_id,
            parser_version=parser_version,
            offset=offset,
            max_bytes=PAGE_BYTES,
        )
        if env["data"] is not None:
            chunks.append(base64.b64decode(env["data"]))
        offset += env["length"]
        if env["storage"] == "omitted" or offset >= env["masked_bytes"]:
            break
        if env["length"] == 0:
            raise NoProgress("a row page returned no bytes")
    data = b"".join(chunks)
    if env["storage"] != "omitted" and _sha256(data) != env["masked_sha256"]:
        raise HashMismatch("masked_sha256 mismatch")
    return data.decode("utf-8"), env


def _trim_whole_chars(data: bytes) -> tuple[str, int]:
    """Decode data without replacement: drop up to 3 leading continuation bytes and an incomplete trailing sequence."""
    lead = 0
    while lead < 3 and lead < len(data) and 0x80 <= data[lead] < 0xC0:
        lead += 1
    body = data[lead:]
    try:
        return body.decode("utf-8"), lead
    except UnicodeDecodeError as exc:
        if exc.start < len(body) - 3:
            raise
        return body[: exc.start].decode("utf-8"), lead


def fetch_row_range(
    reader: Any, session_id: str, producer: str, event_id: str, parser_version: int, offset: int, max_bytes: int
) -> tuple[str, dict[str, Any]]:
    """One masked byte range of a row (one content call), whole characters only, with the header fields of the page."""
    (env,) = reader.named(
        "transcript_row_masked",
        session_id=session_id,
        producer=producer,
        event_id=event_id,
        parser_version=parser_version,
        offset=offset,
        max_bytes=max_bytes,
    )
    if env["storage"] == "omitted" or env["data"] is None:
        return "", {"offset": offset, "length": 0, "masked_bytes": 0, "next_offset": None, "verified": "omitted", "env": env}
    raw = base64.b64decode(env["data"])
    text, lead = _trim_whole_chars(raw)
    length = len(text.encode("utf-8"))
    first = offset + lead
    end = first + length
    whole = offset == 0 and len(raw) == env["masked_bytes"] and lead == 0 and length == len(raw)
    if whole and _sha256(raw) != env["masked_sha256"]:
        raise HashMismatch("masked_sha256 mismatch")
    info = {
        "offset": first,
        "length": length,
        "masked_bytes": env["masked_bytes"],
        "next_offset": end if end < env["masked_bytes"] else None,
        "verified": "yes" if whole else "partial",
        "env": env,
    }
    return text, info


def fetch_session(reader: Any, session_id: str, include_tool_output: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every row of the session tree, each with its verified text, plus the last page's envelope for the header."""
    rows: list[dict[str, Any]] = []
    offset, max_rows, retried = 0, PAGE_ROWS, False
    last: dict[str, Any] = {}
    while True:
        params: dict[str, Any] = {"session_id": session_id, "offset": offset, "max_rows": max_rows}
        if include_tool_output:
            params["include_tool_output"] = True
        try:
            (env,) = reader.named("session_transcript_masked", **params)
        except ResponseTooLargeError:
            if max_rows == 1:
                raise
            max_rows = max(1, max_rows // 2)
            continue
        last = env
        for row in env["rows"]:
            if row["too_large"]:
                text, renv = fetch_row(reader, row["session_id"], row["producer"], row["event_id"], row["parser_version"])
                row = {**row, "text": text, "too_large": False, "mask_counts": renv["mask_counts"]}
            elif row["text"] is not None and _sha256(row["text"].encode("utf-8")) != row["masked_sha256"]:
                raise HashMismatch("masked_sha256 mismatch")
            rows.append(row)
        nxt = env["next_offset"]
        if nxt is None:
            return rows, last
        if nxt <= offset:
            if retried:
                raise NoProgress("a session page made no progress")
            max_rows, retried = 1, True
            continue
        offset = nxt


def fetch_slice(reader: Any, args: argparse.Namespace) -> dict[str, Any]:
    params: dict[str, Any] = {"session_id": args.session_id}
    for name, value in (
        ("last_steps", args.last),
        ("from_step", args.from_step),
        ("to_step", args.to_step),
        ("around_event_id", args.around),
        ("radius", args.radius),
        ("max_row_bytes", args.max_row_bytes),
        ("max_bytes", args.max_bytes),
    ):
        if value is not None:
            params[name] = value
    if args.purposes:
        params["purposes"] = args.purposes.split(",")
    (env,) = reader.named("transcript_slice_masked", **params)
    for row in env["rows"]:
        if (
            row["text"] is not None
            and not row["elided_bytes"]
            and _sha256(row["text"].encode("utf-8")) != row["masked_sha256"]
        ):
            raise HashMismatch("masked_sha256 mismatch")
    return env


def _run_slice(args: argparse.Namespace, reader: Any, out: TextIO) -> int:
    env = fetch_slice(reader, args)
    nonce = secrets.token_hex(8)
    lines: list[str] = []
    for row in env["rows"]:
        lines.append(
            f"[step {row['step']} {row['purpose']} {row['event_id']} masked_bytes={row['masked_bytes']} "
            f"elided_bytes={row['elided_bytes']}]"
        )
        lines.extend((row["text"] or "").splitlines())
    header = (
        f"session={args.session_id} rows={len(env['rows'])} detector={env.get('detector')} "
        f"conflicted_grain_keys={len(env['conflicts'])}"
    )
    _framed(lines, nonce, header, out)
    served = f"{env['first_step']}..{env['last_step']}" if env["first_step"] else "-"
    print(
        f"truncated={str(env['truncated']).lower()} total_steps={env['total_steps']} served_steps={served} "
        f"next_from_step={_num(env['next_from_step'])} served_bytes={env['served_bytes']} "
        f"partial_step={_num(env.get('partial_step'))}",
        file=out,
    )
    return 0


def _framed(lines: list[str], nonce: str, header: str, out: TextIO) -> None:
    print(f"{FRAME_PREFIX} BEGIN {nonce} ===", file=out)
    print(header, file=out)
    for line in lines:
        print(f"> {line}" if line.startswith(FRAME_PREFIX) else line, file=out)
    print(f"{FRAME_PREFIX} END {nonce} ===", file=out)


def _totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for row in rows:
        for key, n in row.get("mask_counts", {}).items():
            total[key] = total.get(key, 0) + n
    return total


class _Persona:
    """The telemetry reader with the persona parameter bound, so the windowed read helper serves persona_runs_window."""

    def __init__(self, lister: Any, persona: str) -> None:
        self.lister, self.persona = lister, persona

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        return self.lister.named(verb, persona=self.persona, **params)


class _Counting:
    def __init__(self, reader: Any) -> None:
        self.reader, self.calls = reader, 0

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        self.calls += 1
        return self.reader.named(verb, **params)


def _persona_runs(args: argparse.Namespace, lister: Any) -> list[dict[str, Any]]:
    reads = _Reads(_Persona(lister, args.persona), "persona_runs_window", sys.stderr)
    for first, last in windows(args.from_day, args.to_day):
        reads.read(first, last)
    rows = [r for r in reads.rows if args.producer in (None, r["producer"])]
    return sorted(rows, key=lambda r: (r["session_started_at"], r["opened_at"] or "", r["agent_run_id"]))


def _num(value: Any) -> str:
    return "-" if value is None else str(value)


def _day(row: dict[str, Any]) -> str:
    return str(row["session_started_at"])[:10]


def _persona_list(rows: list[dict[str, Any]], out: TextIO) -> None:
    for r in rows:
        where = r["host_run_ref"] or r["branch"] or "-"
        print(
            f"{_day(r)} {r['persona']} {r['producer']} {r['model'] or '-'} {r['outcome'] or 'open'} {r['session_id']} {where} "
            f"calls={r['model_call_count']} in={_num(r['tokens_input_total'])} out={_num(r['tokens_output_total'])} "
            f"rows={len(r['transcript_keys'])}",
            file=out,
        )
    _persona_totals(rows, out)


def _persona_totals(rows: list[dict[str, Any]], out: TextIO) -> None:
    conflicted = sum(1 for r in rows if r["derivation_conflicted"])
    keys = sum(len(r["transcript_keys"]) for r in rows)
    print(f"totals runs={len(rows)} transcript_rows={keys} conflicted={conflicted}", file=out)


def _persona_counts(rows: list[dict[str, Any]], out: TextIO) -> None:
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((_day(r), r["persona"], r["producer"], r["model"] or "-"), []).append(r)
    for key in sorted(groups):
        group = groups[key]
        per_session = {r["session_id"]: r for r in group}.values()
        tokens = {k: sum(r[f"tokens_{k}_total"] or 0 for r in per_session) for k in ("input", "output")}
        with_rows = sum(1 for r in group if r["transcript_keys"])
        print(
            f"{' '.join(key)} runs={len(group)} with_transcript={with_rows} in={tokens['input']} out={tokens['output']}",
            file=out,
        )
    _persona_totals(rows, out)


def _key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (row["producer"], row["event_id"], row["parser_version"])


def _read_run(run: dict[str, Any], reader: Any, include_tool_output: bool) -> tuple[list[str], int]:
    keys = run["transcript_keys"]
    if run["producer"] == "litellm":
        wanted = {_key(k) for k in keys}
        rows, _ = fetch_session(reader, run["session_id"], True)
        rows = [r for r in rows if _key(r) in wanted]
    else:
        rows = []
        for k in keys:
            text, _ = fetch_row(reader, run["session_id"], k["producer"], k["event_id"], k["parser_version"])
            rows.append({**k, "text": text})
    lines: list[str] = []
    for row in rows:
        lines.append(f"[row {row['purpose']} {row['event_timestamp']} {row['event_id']}]")
        if include_tool_output or row["purpose"] != "tool_output":
            lines.extend((row["text"] or "").splitlines())
    return lines, len(rows)


def _search(reader: Any, session_id: str, pattern: str, args: argparse.Namespace) -> dict[str, Any]:
    optional = {
        "case_insensitive": args.ignore_case or None,
        "purposes": args.purposes.split(",") if args.purposes else None,
        "max_hits": 0 if args.counts else args.max_hits,
        "snippet_bytes": args.snippet_bytes,
        "from_row": getattr(args, "from_row", None),
    }
    params = {name: value for name, value in optional.items() if value is not None}
    (env,) = reader.named("transcript_search_masked", session_id=session_id, pattern=pattern, **params)
    return env


def _hit_lines(hits: list[dict[str, Any]]) -> list[str]:
    head = ("step", "purpose", "event_id", "producer", "parser_version", "offset", "row_matches")
    return [ln for h in hits for ln in (f"[hit {' '.join(f'{k}={h[k]}' for k in head)}]", *h["snippet"].splitlines())]


def _search_line(envs: list[dict[str, Any]], returned: int) -> str:
    """The one machine line. Over several sessions the flags are combined and next_from_row is '-' (resume with search)."""
    return (
        f"complete={str(all(e['complete'] for e in envs)).lower()} "
        f"truncated={str(any(e['truncated'] for e in envs)).lower()} total_hits={sum(e['counts']['total'] for e in envs)} "
        f"returned={returned} rows_scanned={sum(e['rows_scanned'] for e in envs)} "
        f"rows_unscanned={sum(len(e['unscanned']) for e in envs)} conflicts={sum(len(e['conflicts']) for e in envs)} "
        f"next_from_row={_num(envs[0]['next_from_row']) if len(envs) == 1 else '-'} content_calls={len(envs)}"
    )


def _run_search(args: argparse.Namespace, reader: Any, out: TextIO) -> int:
    env = _search(reader, args.session_id, args.pattern, args)
    skipped = [f"[unscanned {u['event_id']} reason={u['reason']}]" for u in env["unscanned"] if u["reason"] != "time_budget"]
    header = f"session={args.session_id} hits={len(env['hits'])} total_rows={env['total_rows']} "
    header += f"mask_counts={env['mask_counts']} detector={env['detector']}"
    _framed(_hit_lines(env["hits"]) + skipped, secrets.token_hex(8), header, out)
    print(_search_line([env], len(env["hits"])), file=out)
    return 0


def _persona_search(args: argparse.Namespace, rows: list[dict[str, Any]], content: Any, out: TextIO) -> None:
    """Search each session of the listed runs once, then print each run's own hits, filtered by its transcript keys."""
    chosen = [r for r in rows if r["transcript_keys"]][: args.max_runs]
    args.max_hits = 200 if args.max_hits is None else args.max_hits  # the cap is per session, shared with non-run rows
    envs: dict[str, dict[str, Any]] = {}
    for run in chosen:
        if run["session_id"] not in envs:
            env = _search(content, run["session_id"], args.search, args)
            envs[run["session_id"]] = {**env, "complete": env["complete"] and not env["truncated"]}
    nonce, returned = secrets.token_hex(8), 0
    for run in chosen:
        env, keys = envs[run["session_id"]], {_key(k) for k in run["transcript_keys"]}
        hits = [h for h in env["hits"] if _key(h) in keys]
        returned += len(hits)
        header = (
            f"run {run['agent_run_id']} persona={run['persona']} producer={run['producer']} session={run['session_id']} "
            f"hits={len(hits)} complete={str(env['complete']).lower()} next_from_row={_num(env['next_from_row'])}"
        )
        _framed(_hit_lines(hits), nonce, header, out)
    empty = "complete=true truncated=false total_hits=0 returned=0 content_calls=0"
    print(_search_line(list(envs.values()), returned) if envs else empty, file=out)


def _persona_read(args: argparse.Namespace, rows: list[dict[str, Any]], content: Any, out: TextIO) -> None:
    counting = _Counting(content)
    nonce = secrets.token_hex(8)
    chosen = [r for r in rows if r["transcript_keys"]][: args.max_runs]
    listed = read = 0
    for run in chosen:
        lines, got = _read_run(run, counting, args.include_tool_output)
        listed, read = listed + len(run["transcript_keys"]), read + got
        header = (
            f"run {run['agent_run_id']} persona={run['persona']} producer={run['producer']} "
            f"transcript_rows={len(run['transcript_keys'])} rows_read={got}"
        )
        _framed(lines, nonce, header, out)
    print(
        f"read_summary runs={len(chosen)} transcript_rows={listed} rows_read={read} content_calls={counting.calls}",
        file=sys.stderr,
    )


def _run_persona(args: argparse.Namespace, reader: Any, lister: Any, out: TextIO) -> int:
    rows = _persona_runs(args, lister)
    if args.search is not None:
        _persona_totals(rows, out)
        _persona_search(args, rows, reader, out)
    elif args.counts:
        _persona_counts(rows, out)
    elif args.read:
        _persona_totals(rows, out)
        _persona_read(args, rows, reader, out)
    else:
        _persona_list(rows, out)
    return 0


def run(args: argparse.Namespace, reader: Any, out: TextIO, lister: Any = None) -> int:
    if args.command == "persona":
        return _run_persona(args, reader, lister, out)
    if args.command == "slice":
        return _run_slice(args, reader, out)
    if args.command == "search":
        return _run_search(args, reader, out)
    nonce = secrets.token_hex(8)
    if args.command == "session":
        rows, last = fetch_session(reader, args.session_id, args.include_tool_output)
        conflicts = last.get("conflicts") or []
        lines: list[str] = []
        for row in rows:
            lines.append(f"[row {row['purpose']} {row['event_timestamp']} {row['event_id']}]")
            lines.extend((row["text"] or "").splitlines())
        header = (
            f"session={args.session_id} rows={len(rows)} mask_counts={_totals(rows)} detector={last.get('detector')} "
            f"conflicted_grain_keys={len(conflicts)}"
        )
        _framed(lines, nonce, header, out)
        return 0
    if args.offset is not None or args.max_bytes is not None:
        text, info = fetch_row_range(
            reader,
            args.session_id,
            args.producer,
            args.event_id,
            args.parser_version,
            args.offset or 0,
            args.max_bytes or PAGE_BYTES,
        )
        env = info["env"]
        nxt = "none" if info["next_offset"] is None else info["next_offset"]
        header = (
            f"session={args.session_id} rows=1 offset={info['offset']} length={info['length']} "
            f"masked_bytes={info['masked_bytes']} next_offset={nxt} masked_sha256={env.get('masked_sha256')} "
            f"verified={info['verified']} mask_counts={env.get('mask_counts')} detector={env.get('detector')}"
        )
        _framed(text.splitlines(), nonce, header, out)
        return 0
    text, env = fetch_row(reader, args.session_id, args.producer, args.event_id, args.parser_version)
    header = f"session={args.session_id} rows=1 mask_counts={env['mask_counts']} detector={env['detector']}"
    _framed(text.splitlines(), nonce, header, out)
    return 0


def _bounded(low: int, high: int | None) -> Any:
    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError:
            number = low - 1
        if number < low or (high is not None and number > high):
            raise argparse.ArgumentTypeError(f"must be an integer from {low}" + (f" to {high}" if high is not None else ""))
        return number

    return parse


_SEARCH_HELP = (
    "literal search of one session's masked transcript (its UTC day); absent hits under complete=false mean not searched or "
    "conflicted, not absent"
)


def _search_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ignore-case", dest="ignore_case", action="store_true")
    parser.add_argument("--purposes")
    parser.add_argument("--max-hits", dest="max_hits", type=_bounded(0, None), default=None)
    parser.add_argument("--snippet-bytes", dest="snippet_bytes", type=_bounded(0, None), default=None)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="telemetry_content", description=__doc__.splitlines()[0])
    parser.add_argument("--profile", default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    session = sub.add_parser("session")
    session.add_argument("session_id")
    session.add_argument("--include-tool-output", action="store_true")
    sl = sub.add_parser("slice")
    sl.add_argument("session_id")
    anchor = sl.add_mutually_exclusive_group(required=True)
    anchor.add_argument("--last", type=int)
    anchor.add_argument("--from-step", dest="from_step", type=int)
    anchor.add_argument("--around")
    sl.add_argument("--to-step", dest="to_step", type=int)
    sl.add_argument("--radius", type=int)
    sl.add_argument("--purposes")
    sl.add_argument("--max-row-bytes", dest="max_row_bytes", type=int)
    sl.add_argument("--max-bytes", dest="max_bytes", type=int)
    search = sub.add_parser("search", help=_SEARCH_HELP, description=_SEARCH_HELP)
    search.add_argument("session_id")
    search.add_argument("pattern")
    _search_flags(search)
    search.add_argument("--from-row", dest="from_row", type=_bounded(0, None), default=None)
    search.add_argument("--counts", action="store_true")
    row = sub.add_parser("row")
    row.add_argument("session_id")
    row.add_argument("producer")
    row.add_argument("event_id")
    row.add_argument("parser_version", type=int)
    row.add_argument("--offset", type=_bounded(0, None), default=None)
    row.add_argument("--max-bytes", type=_bounded(4, PAGE_BYTES), default=None)
    persona = sub.add_parser("persona", help="list, read or search verdict-persona runs")
    persona.add_argument("persona")
    persona.add_argument("--from", dest="from_day", type=date.fromisoformat, required=True)
    persona.add_argument("--to", dest="to_day", type=date.fromisoformat, required=True)
    persona.add_argument("--producer", choices=("litellm", "claude_code"), default=None)
    mode = persona.add_mutually_exclusive_group()
    mode.add_argument("--counts", action="store_true")
    mode.add_argument("--read", action="store_true")
    mode.add_argument("--search", default=None, help=_SEARCH_HELP)
    _search_flags(persona)
    persona.add_argument("--include-tool-output", action="store_true")
    persona.add_argument("--max-runs", type=int, default=10)
    return parser


def main(argv: list[str] | None = None, reader: Any = None, out: TextIO | None = None, lister: Any = None) -> int:
    args = _parser().parse_args(argv)
    out = out if out is not None else sys.stdout
    try:
        if args.command == "persona" and lister is None:
            lister = make_routed_reader(args.profile)
        return run(args, reader if reader is not None else content_reader(args.profile), out, lister)
    except WindowFailed as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except HashMismatch:
        print("error: hash_mismatch", file=sys.stderr)
        return 2
    except NoProgress:
        print("error: no_progress", file=sys.stderr)
        return 1
    except ReaderInvokeError as exc:
        error_type = str((exc.body or {}).get("error_type") or f"http_{exc.status}")
        print(f"error: {error_type}", file=sys.stderr)
        return 3 if error_type == "outside_read_window" else 1
    except Exception as exc:  # noqa: BLE001 -- the error line names a class, never a message, URL or value
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
