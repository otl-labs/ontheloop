"""The stop a telemetry alarm puts on agent work after four hours, and what ends it (rec-7436).

Rules: docs/contracts/telemetry-alarm-stop.yaml. scripts/ci/telemetry_alarm_recs.py files the alarm recs; the first line of a
rec's context lists the firings. .claude/hooks/telemetry_stop.py asks `check` whether this clone may change the repository. A
signal to the operator, never a barrier (Decision 307 cl.4): every input but the release is agent-writable.

CLI: status | cause REC TEXT | repair REC|reads | release
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from scripts import paths, repo_identity
from scripts.ci.telemetry_alarm_recs import _HEADER, SOURCE, _instant, _z

READS = "reads"
WORKFLOW = "telemetry-stop-release.yml"
TITLE = "telemetry-stop-release"
ENVIRONMENT = "approved-text"
_ENTRY = re.compile(r"(rec-[0-9]+|reads)=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)")
_CAUSE = re.compile(r"^ROOT CAUSE: \S.{20,} \(firings up to (\S+Z)\)$", re.MULTILINE)
_REPAIR_LINE = "Repair declared {at}; edits, commits and pushes carry on there while telemetry stops other work."


@dataclass(frozen=True)
class Stop:
    subject: str  # the rec, or READS
    alarm: str
    newest: str
    since: str


@dataclass(frozen=True)
class Rules:
    after: timedelta
    clear_for: timedelta
    recheck: timedelta
    repair_for: timedelta
    per_release: int
    effective: datetime


def rules() -> Rules:
    doc = yaml.safe_load(paths.contract("telemetry-alarm-stop.yaml").read_text(encoding="utf-8"))["values"]
    return Rules(
        timedelta(hours=doc["stop_after_hours"]),
        timedelta(minutes=doc["clear_verdict_minutes"]),
        timedelta(minutes=doc["recheck_minutes"]),
        timedelta(hours=doc["repair_hours"]),
        doc["stops_per_release"],
        _instant(doc["effective_from"]),
    )


def stops(rows: Iterable[dict[str, Any]], on: set[str], released: dict[str, datetime], now: datetime, r: Rules) -> list[Stop]:
    """The open alarm recs that stop work now, oldest first."""
    found = []
    for row in rows:
        header = _HEADER.match(row.get("context") or "")
        if row.get("status") != "open" or header is None:
            continue
        times = [_instant(t) for t in header.group(3).split(",")]
        if released.get(row["id"], r.effective - timedelta(days=36500)) >= times[-1]:
            continue
        known = max((_instant(t) for t in _CAUSE.findall(row["context"])), default=None)
        unexplained = [t for t in times if t >= r.effective and (known is None or t > known)]
        filed = _instant(str(row["created_timestamp"]))
        clocks = [max(filed, unexplained[0])] if unexplained else []
        if header.group(1) in on:
            clocks.append(max(filed, times[-1], r.effective))
        if clocks and now - min(clocks) >= r.after:
            found.append(Stop(row["id"], header.group(1), _z(times[-1]), _z(min(clocks) + r.after)))
    return sorted(found, key=lambda s: (s.since, s.subject))


def git_write(command: str) -> bool:
    """True when a shell command's own text commits or pushes with git, behind a wrapper such as env or timeout too."""
    from scripts.session import protected_action_shell as shell  # noqa: PLC0415
    from scripts.session.handoff_push_parse import GIT_ARG_GLOBALS  # noqa: PLC0415

    wrappers = shell.WRAPPERS | {"setsid", "flock"}
    takes_value = GIT_ARG_GLOBALS | {"--attr-source"}
    for simple in shell.walk(command).commands:
        named = list(simple.words)
        if simple.command in wrappers:
            named = named[next((i for i, w in enumerate(named) if w.rsplit("/", 1)[-1] == "git"), len(named)) :]
        elif simple.command != "git":
            continue
        words = iter(named[1:])
        for word in words:
            if word in takes_value:
                next(words, None)
            elif not word.startswith("-"):
                if word in ("commit", "push"):
                    return True
                break
    return False


# -- live reads ---------------------------------------------------------------------------------------------------------------


def read_rows() -> list[dict[str, Any]]:
    from scripts.rec_episode import find_recs  # noqa: PLC0415

    return find_recs(SOURCE)


def read_on(names: Sequence[str]) -> set[str]:
    from scripts.aws_profile import resolve_aws_profile  # noqa: PLC0415
    from scripts.ci.telemetry_alarm_recs import aws_cli  # noqa: PLC0415
    from scripts.settings import load  # noqa: PLC0415

    profile = resolve_aws_profile()
    where = ["--region", str(load().get("clouds.aws.region").value), *(["--profile", profile] if profile else [])]
    alarms = aws_cli(["cloudwatch", "describe-alarms", "--alarm-names", *names, *where])["MetricAlarms"]
    return {a["AlarmName"] for a in alarms if a["StateValue"] == "ALARM"}


def _runs() -> list[dict[str, Any]]:
    """The newest 100 release runs dispatched from main; unfiltered, because GitHub's filtered listings lag (rec-5909)."""
    from scripts.roadmap.approved_text_github import API, http_get  # noqa: PLC0415

    url = f"{API}/repos/{repo_identity.full_name()}/actions/workflows/{WORKFLOW}/runs?per_page=100"
    rows = http_get(url, os.environ.get("GH_TOKEN") or None, 10)["workflow_runs"]
    return [r for r in rows if r["path"] == f".github/workflows/{WORKFLOW}" and r["head_branch"] == "main"]


def entries(title: str) -> dict[str, datetime]:
    """What a release run's title names, empty unless every word after the first fits."""
    words = title.split()
    parsed = [_ENTRY.fullmatch(w) for w in words[1:]]
    if words[:1] != [TITLE] or not all(parsed):
        return {}
    return {m.group(1): _instant(m.group(2)) for m in parsed if m}


def read_released(subjects: set[str], runs: Callable[[], list[dict[str, Any]]] = _runs) -> dict[str, datetime]:
    """subject -> the time a release covers, proven from GitHub's record of the Environment approval."""
    from scripts.roadmap.approved_text_github import approvals  # noqa: PLC0415
    from scripts.roadmap.approved_text_provenance import DEADLINE_SECONDS, Deadline  # noqa: PLC0415

    out: dict[str, datetime] = {}
    for run in runs():
        named = {s: t for s, t in entries(str(run["display_title"])).items() if s in subjects}
        if not named or run["conclusion"] != "success":
            continue
        records = approvals(repo_identity.full_name(), run["id"], Deadline(DEADLINE_SECONDS))
        if any(a.get("state") == "approved" and ENVIRONMENT in [e.get("name") for e in a["environments"]] for a in records):
            for subject, covers in named.items():
                out[subject] = max(covers, out.get(subject, covers))
    return out


@dataclass(frozen=True)
class Reads:
    rows: Callable[[], list[dict[str, Any]]] = read_rows
    on: Callable[[Sequence[str]], set[str]] = read_on
    released: Callable[[set[str]], dict[str, datetime]] = read_released


_READS = Reads()


# -- this clone's verdict -----------------------------------------------------------------------------------------------------


def _state_path() -> Path:
    return paths.role("logs") / ".telemetry-stop.json"


def _load() -> dict[str, Any]:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)


def _evaluate(now: datetime, r: Rules, reads: Reads) -> list[Stop]:
    rows = [row for row in reads.rows() if _HEADER.match(row.get("context") or "")]
    names = sorted({m.group(1) for row in rows if (m := _HEADER.match(row["context"]))})
    on = reads.on(names) if names else set()
    found = stops(rows, on, {}, now, r)
    return stops(rows, on, reads.released({s.subject for s in found}), now, r) if found else []


def check(now: datetime, *, fresh: bool = False, reads: Reads = _READS, r: Rules | None = None) -> list[Stop]:
    """The stops on this clone, from the stored verdict while it is young. An unreadable source keeps the last verdict and,
    once `after` has passed since the first failed read, is a stop of its own."""
    r = r or rules()
    state = _load()
    held = [Stop(**s) for s in state.get("stops", [])]
    failing = state.get("failing_since")
    age = now - _instant(state["checked_at"]) if state.get("checked_at") else None
    keep = r.recheck if held or failing else r.clear_for
    if fresh or age is None or not timedelta(0) <= age < keep:
        _save({**state, "checked_at": _z(now), "failing_since": failing or _z(now)})
        try:
            held = _evaluate(now, r, reads)
            failing = None
        except Exception as exc:  # noqa: BLE001 -- the class alone is printed; the last verdict stands
            print(f"telemetry_stop: unreadable ({type(exc).__name__}); the last verdict stands", file=sys.stderr)
            failing = failing or _z(now)
        held = [s for s in held if s.subject != READS]
        if failing and now - _instant(failing) >= r.after and not _reads_released(now, reads):
            held.append(
                Stop(READS, "alarm recs, alarm states or releases unreadable", failing, _z(_instant(failing) + r.after))
            )
        _save({**state, "checked_at": _z(now), "failing_since": failing, "stops": [s.__dict__ for s in held]})
    return held


def _reads_released(now: datetime, reads: Reads) -> bool:
    try:
        return reads.released({READS}).get(READS, now) > now
    except Exception:  # noqa: BLE001 -- no proof of a release is no release
        return False


def _repairable(held: Sequence[Stop]) -> set[str]:
    """What stops work, and READS from the first failed read on: no line can be written on a rec that cannot be read."""
    return {s.subject for s in held} | ({READS} if _load().get("failing_since") else set())


def repairing(now: datetime, held: Sequence[Stop]) -> bool:
    """True when this clone declared itself the repair of a stop that is on, of unreadable sources, or of a red on main."""
    declared = {s: until for s, until in _load().get("repairs", {}).items() if _instant(until["until"]) > now}
    return any(d["red"] or s in _repairable(held) for s, d in declared.items())


def message(held: Sequence[Stop]) -> str:
    listed = "; ".join(f"{s.subject} ({s.alarm}, since {s.since})" for s in held)
    cli = "bin/venv-python -m scripts.session.telemetry_stop"
    return (
        f"[telemetry_stop] AGENT WORK IS STOPPED: {listed}. Telemetry may not be recorded, and the operator asked for agents "
        "to stop so that they notice. Edits in the repository, commits and pushes are refused; reading, answering them, "
        "merging a finished pull request and CI carry on. Now: answer the operator's message if there is one, "
        f"run `{cli} release` (it opens the operator's release run once and says who posts the card), tell them in one "
        "line that work is stopped and by which rec, and end your turn. Keep unfinished work as a patch outside the repo "
        f"if this machine may go. Only if your task is the repair of one of these, or of a red on main: `{cli} repair <rec>` "
        "lets this clone work (`repair reads` while the recs cannot be read). A repair ends the stop when the alarm is off "
        f'and `{cli} cause <rec> "<cause and fix>"` is '
        f"recorded. `{cli} status` checks again."
    )


# -- the verbs ----------------------------------------------------------------------------------------------------------------


def _append(rec_id: str, line: str) -> None:
    from scripts.ops_data_portal import update_rec  # noqa: PLC0415
    from src.common.ducklake_reader_client import make_reader  # noqa: PLC0415

    reader: Any = make_reader()
    (row,) = reader.named("recs_by_ids", ids=rec_id)
    if row["status"] != "open":
        raise SystemExit(f"{rec_id} is {row['status']}, so nothing was written")
    update_rec(rec_id, {"context": f"{row['context']}\n{line}"})


def record_cause(rec_id: str, text: str, rows: Sequence[dict[str, Any]], write: Callable[[str, str], None] = _append) -> str:
    mine = [r for r in rows if r["id"] == rec_id and _HEADER.match(r.get("context") or "")]
    if not mine:
        raise SystemExit(f"{rec_id} is not an open telemetry alarm rec")
    header = _HEADER.match(mine[0]["context"])
    assert header is not None
    line = f"ROOT CAUSE: {' '.join(text.split())} (firings up to {header.group(3).split(',')[-1]})"
    if not _CAUSE.fullmatch(line):
        raise SystemExit("name the cause and its fix in 21 characters or more")
    write(rec_id, line)
    return line


def declare_repair(
    subject: str, now: datetime, held: Sequence[Stop], reds: set[str], r: Rules, write: Callable[[str, str], None] = _append
) -> str:
    red = subject in reds
    if not red and subject not in _repairable(held):
        raise SystemExit(f"{subject} neither stops work nor is an open red on main")
    if subject != READS:
        write(subject, _REPAIR_LINE.format(at=_z(now)))
    until = _z(now + r.repair_for)
    state = _load()
    _save({**state, "repairs": {**state.get("repairs", {}), subject: {"until": until, "red": red}}})
    where = "no recommendation can carry this, so say" if subject == READS else "say"
    return f"this clone may edit, commit and push for {subject} until {until}; {where} in this thread that it is the repair"


def _dispatch(words: str) -> str:
    """Start the release run and name its page, through the human_approval adapter's own client."""
    from scripts.roadmap.approved_text_github import API, http_post  # noqa: PLC0415

    repo = repo_identity.full_name()
    body = {"ref": "main", "inputs": {"stops": words}, "return_run_details": True}
    sent = http_post(
        f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", os.environ.get("GH_TOKEN") or None, body, 10
    )
    return f"https://github.com/{repo}/actions/runs/{sent['workflow_run_id']}"


def release(
    held: Sequence[Stop],
    now: datetime,
    r: Rules,
    runs: Callable[[], list[dict[str, Any]]] = _runs,
    dispatch: Callable[[str], str] = _dispatch,
) -> tuple[str, str]:
    """(state, url): the waiting run that covers every stop, opened when there is none."""
    want = {s.subject: _instant(s.newest) if s.subject != READS else now + timedelta(hours=24) for s in held[: r.per_release]}
    for run in runs():
        named = entries(str(run["display_title"]))
        if run["status"] == "waiting" and all(s in named and (s == READS or named[s] >= t) for s, t in want.items()):
            return "already_open", str(run["html_url"])
    try:
        return "opened", dispatch(" ".join(f"{s}={_z(t)}" for s, t in want.items()))
    except Exception as exc:  # noqa: BLE001 -- the class alone is printed
        raise SystemExit(f"the release run could not be started ({type(exc).__name__}); tell the operator") from None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.session.telemetry_stop")
    sub = parser.add_subparsers(dest="verb", required=True)
    sub.add_parser("status")
    sub.add_parser("release")
    cause = sub.add_parser("cause")
    cause.add_argument("rec")
    cause.add_argument("text")
    sub.add_parser("repair").add_argument("subject")
    args = parser.parse_args(argv)
    now, r = datetime.now(timezone.utc), rules()
    if args.verb == "cause":
        print(record_cause(args.rec, args.text, read_rows()))
        return 0
    held = check(now, fresh=True, r=r)
    if args.verb == "status":
        print(f"STOPPED {' '.join(s.subject for s in held)}" if held else "CLEAR")
        if _load().get("failing_since"):
            print(f"UNREADABLE since {_load()['failing_since']}")
        return 1 if held else 0
    if args.verb == "repair":
        from scripts.rec_episode import find_recs  # noqa: PLC0415

        reds = {str(x["id"]) for x in find_recs("ci_rca")} if args.subject != READS else set()
        print(declare_repair(args.subject, now, held, reds, r))
        return 0
    if not held:
        print("CLEAR: nothing to release")
        return 0
    state, url = release(held, now, r)
    print(f"RELEASE {state} {url}")
    print(
        "Post one card to the operator with this link, naming the alarms and what repairs them."
        if state == "opened"
        else "Another agent opened it and posts the card: post none."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
