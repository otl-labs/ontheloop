"""The keyed-sequence verb of the run and run-fallback persona steps (PLAN-plan-critic-add; T4.29 c3).

Runs each routed persona in prepared/routes.json, scout first, as persona-request | launcher run | persona-record: three
child processes joined by OS pipes this module never reads, so the provider key stays pipe-only (Decision 263, 2026-11-24
Update). The privileged child's argv is a fixed constant, guard-pinned, never built from input.
Each route gets its own run ordinal (PERSONA_RUN_ORDINAL, with PERSONA_ROUTE) so its telemetry identity is its own
(telemetry-event-envelope.yaml LL-1); its results and telemetry files are written before the next route starts. Exit status
follows persona-record's only, as the old pipeline did under bash -e without pipefail, so a refused or outage run still
reaches the final container probe. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

ROUTE_ID = re.compile(r"[a-z][a-z0-9_]*")
ORDINAL = re.compile(r"[1-9][0-9]{0,2}")
SELECTOR, ORDINAL_VAR, OUTAGE_VAR = "PERSONA_ROUTE", "PERSONA_RUN_ORDINAL", "PERSONA_OUTAGE_ROUTES"
ORDER = ("decision_scout", "plan_critic")
RUN_PY = str(Path(__file__).resolve().parent / "run.py")
REQUEST_ARGV = [sys.executable, "-I", RUN_PY, "persona-request"]
RECORD_ARGV = [sys.executable, "-I", RUN_PY, "persona-record"]
LAUNCHER_ARGV = ["sudo", "/usr/bin/python3", "-I", "-S", "/usr/local/lib/persona-egress/egress_launcher.py", "run"]
ROUTES = Path("prepared") / "routes.json"
RESULTS = Path("results")


class Refused(Exception):
    """A refusal: no route runs and the step exits 1."""


def retry_ordinal(env: Mapping[str, str]) -> int | None:
    """The run's gha retry ordinal: 1 with both variables unset, PERSONA_RUN_ORDINAL (1 to 999) with both set, else None."""
    if SELECTOR not in env and ORDINAL_VAR not in env:
        return 1
    value = env.get(ORDINAL_VAR, "")
    return int(value) if SELECTOR in env and ORDINAL.fullmatch(value) else None


def ordered_routes() -> list[str]:
    try:
        doc = json.loads(ROUTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused("routes.json is absent or unparseable") from None
    routes = doc.get("routes") if isinstance(doc, dict) else None
    if not isinstance(routes, list) or not all(isinstance(r, str) and ROUTE_ID.fullmatch(r) for r in routes):
        raise Refused("the routes list is malformed")
    ranked = sorted(routes, key=lambda r: ORDER.index(r) if r in ORDER else len(ORDER))
    if len(set(ranked)) != len(ranked) or len(ranked) == 0 or (len(ranked) > 1 and ranked != list(ORDER)):
        raise Refused("the routes list is not one route or exactly the scout then the critic")
    return ranked


def outage_selection(env: Mapping[str, str], routes: list[str]) -> list[str]:
    """The routes the fallback job runs: those in PERSONA_OUTAGE_ROUTES, or every route when it is empty."""
    raw = env.get(OUTAGE_VAR, "")
    if raw == "":
        return routes
    tokens = raw.split(" ")
    if len(set(tokens)) != len(tokens) or any(not ROUTE_ID.fullmatch(t) or t not in routes for t in tokens):
        raise Refused("PERSONA_OUTAGE_ROUTES names an unknown, duplicate or malformed route")
    return [r for r in routes if r in tokens]


def run_route(route: str, ordinal: int, env: Mapping[str, str]) -> tuple[int, int, int]:
    """One persona run through its own pipes; returns (request, launcher, record) exit statuses."""
    child = {**env, SELECTOR: route, ORDINAL_VAR: str(ordinal)}
    first_read, first_write = os.pipe()
    second_read, second_write = os.pipe()
    codes = [127, 127, 127]
    procs: list[tuple[int, subprocess.Popen[bytes]]] = []
    specs = (
        (REQUEST_ARGV, {"stdout": first_write}),
        (LAUNCHER_ARGV, {"stdin": first_read, "stdout": second_write}),
        (RECORD_ARGV, {"stdin": second_read}),
    )
    try:
        for index, (argv, pipes) in enumerate(specs):
            try:
                procs.append((index, subprocess.Popen(argv, env=child, **pipes)))  # type: ignore[call-overload]
            except OSError:
                continue
    finally:
        for fd in (first_read, first_write, second_read, second_write):
            os.close(fd)
    for index, proc in procs:
        codes[index] = proc.wait()
    return codes[0], codes[1], codes[2]


def sequence(env: Mapping[str, str]) -> int:
    job = env.get("GITHUB_JOB", "")
    routes = ordered_routes()
    if job == "run-fallback":
        routes = outage_selection(env, routes)
    failed = False
    for ordinal, route in enumerate(routes, start=1):
        request, launcher, record = run_route(route, ordinal, env)
        print(
            f"PERSONA-SEQUENCE route={route} ordinal={ordinal} request={request} launcher={launcher} record={record}",
            file=sys.stderr,
            flush=True,
        )
        failed = failed or record != 0
    if job == "run":
        outage = [r for r in routes if (RESULTS / f"outage-{r}.json").exists()]
        with open(env.get("GITHUB_OUTPUT", os.devnull), "a", encoding="utf-8") as handle:
            handle.write(f"primary_outage={'true' if outage else 'false'}\noutage_routes={' '.join(outage)}\n")
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    try:
        return sequence(os.environ)
    except Refused as exc:
        print(f"PERSONA-SEQUENCE REFUSED {exc}", file=sys.stderr, flush=True)
        return 1
