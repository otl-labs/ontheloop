"""The chain guard pins the keyed-sequence line as the run jobs' one persona step and the outage-routes plumbing."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common
from scripts.checks.ci_guards import _persona_verdict_fallback as f
from scripts.checks.ci_guards import validate_persona_verdict_chain as v

LIVE = Path(_common.ROOT)
LINE = v.RUN_PREFIX + "keyed-sequence"


def _doc() -> dict[str, Any]:
    return copy.deepcopy(yaml.safe_load((LIVE / v.VERDICT).read_text(encoding="utf-8")))


def _evidence() -> dict[str, Any]:
    return yaml.safe_load((LIVE / v.EVIDENCE).read_text(encoding="utf-8"))


def _problems(edit: Callable[[dict[str, Any]], None] | None = None) -> list[str]:
    doc = _doc()
    if edit:
        edit(doc)
    return v.verdict_problems(doc, _evidence())


def _step(doc: dict[str, Any], job: str, name: str) -> dict[str, Any]:
    (found,) = [s for s in doc["jobs"][job]["steps"] if s.get("name") == name]
    return found


def test_live_persona_steps_are_the_keyed_sequence_line() -> None:
    doc = _doc()
    assert _problems() == []
    for job in ("run", "run-fallback"):
        assert _step(doc, job, "Run the fixture persona")["run"] == LINE
    assert doc["jobs"]["run"]["outputs"]["outage_routes"] == "${{ steps.run-persona.outputs.outage_routes }}"
    env = _step(doc, "run-fallback", "Run the fixture persona")["env"]
    assert env["PERSONA_OUTAGE_ROUTES"] == f.OUTAGE_ENV == "${{ needs.run.outputs.outage_routes }}"


def test_the_old_pipeline_is_refused_in_both_run_jobs() -> None:
    old = v.RUN_PREFIX + "persona-request | sudo /usr/bin/python3 -I -S /x run | " + v.RUN_PREFIX + "persona-record"
    for job in ("run", "run-fallback"):
        problems = _problems(lambda d, job=job: _step(d, job, "Run the fixture persona").update({"run": old}))
        assert problems, job


def test_the_keyed_sequence_line_is_refused_outside_the_run_jobs() -> None:
    problems = _problems(lambda d: d["jobs"]["prepare"]["steps"].append({"name": "x", "run": LINE}))
    assert problems


def test_outage_routes_plumbing_is_pinned() -> None:
    assert _problems(lambda d: _step(d, "run-fallback", "Run the fixture persona")["env"].pop("PERSONA_OUTAGE_ROUTES"))
    assert _problems(lambda d: _step(d, "run", "Run the fixture persona")["env"].update({"PERSONA_OUTAGE_ROUTES": "x"}))
    assert _problems(lambda d: d["jobs"]["run"]["outputs"].pop("outage_routes"))
    assert _problems(
        lambda d: _step(d, "run-fallback", "Run the fixture persona")["env"].update(
            {"PERSONA_OUTAGE_ROUTES": "${{ github.event.x }}"}
        )
    )


def test_result_uploads_run_always() -> None:
    for job, name in (("run", "Upload verdict results"), ("run-fallback", "Upload fallback verdict results")):
        assert _step(_doc(), job, name)["if"] == "always()"
        assert _problems(lambda d, job=job, name=name: _step(d, job, name).pop("if"))
