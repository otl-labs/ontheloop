"""Every string a reviewer returns is shown as plain text in the planned checks (rec-7621)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from scripts.closing_list import document
from scripts.personas import closing_list_input, execute, override, post_verdict, shown_text

ROOT = Path(__file__).resolve().parents[2]
SHA = "e" * 40
SAMPLE = "[x](https://x.test) ![i](https://x.test/i.png) <img src=y> @octocat `tick` --> \u2028after"
MARKS = ("x.test", "@octocat", "<img", "-->", "tick", "\u2028")
FAILING = ("BLOCK", "REVISE")
PATTERNED = (
    "line:1",
    "a.py:1:testing",
    "contradict:1",
    "spirit:1",
    "NS.1",
    "roadmap:T1",
    "none",
    "whole-plan",
    "rec-1",
    "whole-list",
)


def _instance(schema: dict[str, Any], key: str = "") -> Any:
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        failing = [v for v in schema["enum"] if v in FAILING]
        return failing[-1] if key == "verdict" and failing else schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {k: _instance(v, k) for k, v in schema["properties"].items()}
    if kind == "array":
        return [_instance(schema["items"], key)]
    if kind == "integer":
        return schema.get("minimum", 1)
    if kind == "boolean":
        return True
    assert kind == "string", (key, schema)
    if "pattern" in schema:
        return next(v for v in PATTERNED if re.search(schema["pattern"], v))
    return f"{key} {SAMPLE}"


def _plan(tmp_path: Path, routes_doc: dict[str, Any], results: dict[str, Any]) -> list[dict[str, Any]]:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "results").mkdir()
    resolution = {"resolved": True, "head_sha": SHA, "allowlisted": True, "number": 7}
    (work / "prepared" / "resolution.json").write_text(json.dumps(resolution))
    (work / "prepared" / "routes.json").write_text(json.dumps(routes_doc))
    for route, result in results.items():
        (work / "results" / f"{route}.json").write_text(json.dumps(result))
    return post_verdict.plan_all(ROOT, work, "o/r", "t")


def _assert_plain(body: dict[str, Any]) -> None:
    assert not any(mark in body["title"] for mark in MARKS), body["title"]
    outside = re.sub(r"`[^`]*`", "", body["summary"])
    assert not any(mark in outside for mark in MARKS), body["summary"]
    lines = (body["text"] or "").split("\n")
    while lines and lines[0].startswith(shown_text.MACHINE_PREFIX):
        line = lines.pop(0)
        assert line.endswith(" -->")
        payload = line[line.index("{") : -len(" -->")]
        assert "<" not in payload and ">" not in payload
        assert isinstance(json.loads(payload), dict)
    if lines and lines != [""]:
        assert lines[0] == shown_text.FENCE_OPEN and lines[-1] == shown_text.FENCE, body["text"]
        assert not any("`" in line for line in lines[1:-1]), body["text"]


def _closing_list_report(root: Path, _resolution: Any, output: dict[str, Any], _repo: str, _token: str | None) -> str:
    row = {"id": "rec-1", "claim": "done", "priority": "Low", "title": "t", "file": "", "context": "c", "acceptance": ""}
    rel = f"{document.folder()}2027-01-04.yaml"
    return "\n".join(closing_list_input.report(root, rel, document.dump("2027-01-04", [row]), output))


@pytest.mark.parametrize("approved", [False, True])
def test_every_reviewer_string_is_plain_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, approved: bool) -> None:
    approval = {"run_id": 70, "approver": "op", "approved_at": "t", "url": "https://example.invalid/70"}
    monkeypatch.setattr(override, "lookup", lambda *a: approval if approved else None)
    monkeypatch.setenv("GITHUB_RUN_ID", "900")
    monkeypatch.setitem(shown_text.REPORTS, "closing_list_reviewer", _closing_list_report)
    routes = execute.keyed_personas(ROOT)
    assert routes
    for route in routes:
        ok = _instance(execute.schema_for(ROOT, route, "output") or {})
        failure_schema = execute.failure_schema_for(ROOT, route)
        outputs = [ok]
        if failure_schema:
            outputs.append(_instance(failure_schema))
        for n, out in enumerate(outputs):
            result = {
                "route": route,
                "exit_code": 0,
                "timed_out": False,
                "stdout": json.dumps(out),
                "run_ref": "litellm:gha:900/1/run/1/run",
                "reads": [{"tree": SAMPLE, "op": SAMPLE}],
                "not_examined": [SAMPLE],
            }
            (body,) = _plan(tmp_path / f"{route}-{n}", {"routes": [route], "plan_paths": []}, {route: result})
            _assert_plain(body)
            if not approved:
                assert "x.test" in body["summary"] + str(body["text"]), route
            assert body["title"].startswith(("verdict ", "failed: ", "REVISE ", "BLOCK ", "FLAGS_FOUND ")), body["title"]
    ident = f"contradict:1 {SAMPLE}"
    entry = {
        "route": "decision_scout",
        "verdict": "BLOCK",
        "blocking_ids": [ident],
        "titles": {ident: SAMPLE},
        "cites": [],
        "fingerprints": {},
        "from_head": "a" * 40,
        "from_check_run_id": 5,
    }
    (carried,) = _plan(tmp_path / "carried", {"routes": [], "carried": [entry]}, {})
    _assert_plain(carried)
    assert "x.test" in str(carried["text"])
    assert ("x.test" in carried["summary"]) is approved
