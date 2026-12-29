"""The check engine works from the installed package alone, on checks that a project supplies (rec-6817)."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import scripts.checks.registry as registry
from ontheloop import checks
from scripts.checks._common import ROOT

# Spelled out: a change under this folder selects this test only if the test holds the folder as one string (rec-6814).
_SOURCE = ROOT / "packages/ontheloop-py" / "src"

_CHECK = """
from ontheloop.checks import examined, failure_detail, register


@register("no_todo")
def no_todo(failed):
    lines = open("notes.txt").read().splitlines()
    examined(len(lines), unit="lines")
    wrong = [line for line in lines if "TODO" in line]
    if wrong:
        failure_detail(wrong)
        failed.append("notes.txt holds a TODO")
"""

_RUN = """
import json, sys
sys.path[:0] = [sys.argv[1], "."]
from ontheloop import checks
entries = {"no_todo": checks.Entry("no_todo", "project_checks")}
failed = []
with checks.outcome_scope("no_todo"):
    checks.resolve(entries, "no_todo")(failed)
detail = checks.pop_failure_detail()
outcome = checks.build_outcome("no_todo", "check", checks.pop_declaration(), bool(failed))
print(json.dumps({
    "status": outcome.status, "count": outcome.examined_count, "failed": failed, "detail": detail,
    "registered": sorted(checks.load_checks(entries.values())),
    "repository": sorted(m for m in sys.modules if m.split(".")[0] in ("scripts", "src")),
}))
"""


def _run_in(project: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    command = [sys.executable, "-I", "-c", _RUN, str(_SOURCE)]
    done = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_engine_in_the_package_runs_a_check_supplied_by_a_project(tmp_path: Path) -> None:
    (tmp_path / "project_checks.py").write_text(_CHECK, encoding="utf-8")
    (tmp_path / "notes.txt").write_text("one\ntwo\n", encoding="utf-8")
    clean = {"status": "enforced", "count": 2, "failed": [], "detail": None, "registered": ["no_todo"], "repository": []}
    assert _run_in(tmp_path) == clean

    (tmp_path / "notes.txt").write_text("one\nTODO two\n", encoding="utf-8")
    found = {"status": "failed", "failed": ["notes.txt holds a TODO"], "detail": ["TODO two"]}
    assert _run_in(tmp_path) == clean | found


def test_the_public_names_are_what_a_check_is_written_with() -> None:
    assert set(checks.__all__) == {"Check", "Entry", "examined", "failure_detail", "register", "skipped"}
    assert [f.name for f in dataclasses.fields(checks.Check)] == ["name"]
    assert [f.name for f in dataclasses.fields(checks.Entry)] == ["name", "module", "attr"]


def test_the_registry_here_hands_on_the_engine_and_keeps_no_copy() -> None:
    """Every engine name on registry.py is the package's own object, except the five this repository extends."""
    extended = {"Check", "Entry", "get_check", "register", "resolve"}
    engine = {n: v for n, v in vars(checks).items() if getattr(v, "__module__", "") == checks.__name__}
    handed_on = {n for n in engine if hasattr(registry, n)} - extended
    assert {"examined", "skipped", "failure_detail", "outcome_scope", "pop_declaration", "build_outcome"} <= handed_on
    assert [n for n in sorted(handed_on) if getattr(registry, n) is not engine[n]] == []
    assert issubclass(registry.Check, checks.Check) and issubclass(registry.Entry, checks.Entry)
    assert registry.all_checks().keys() >= registry._ALL_ENTRIES.keys()
