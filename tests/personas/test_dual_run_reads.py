"""One comparison asks GitHub each question once and reads no head of a PR it never pairs (rec-6636)."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from scripts.persona_contracts import findings_read
from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import registration
from tests.personas.dual_run_fakes import FakeGet, _commit, sha, verdict_run

ROW = registration.parse_row((findings_read.ROOT / registration.PATH).read_text(encoding="utf-8"), "plan_critic")
PLAN_HEAD, CODE_HEAD = sha("a1"), sha("c3")


class TwoPrs(FakeGet):
    """PR 7 changes a plan only, PR 8 changes code."""

    def __call__(self, path: str) -> tuple[int, bytes]:
        number = re.search(r"/pulls/([78])(?:/(files|commits))?(?:\?|$)", path)
        if not number:
            if "check-runs" in path:
                self.paths.append(path)
                return 200, json.dumps({"check_runs": []}).encode()
            return super().__call__(path)
        self.paths.append(path)
        pr, part = int(number.group(1)), number.group(2)
        head = PLAN_HEAD if pr == 7 else CODE_HEAD
        if part == "files":
            name = "docs/plans/PLAN-x.yaml" if pr == 7 else "scripts/a.py"
            return 200, json.dumps([{"filename": name}]).encode()
        if part == "commits":
            return 200, json.dumps([_commit(head, "2026-11-28T09:00:00Z")]).encode()
        doc = {"state": "closed", "created_at": "2026-11-28T08:00:00Z", "merged_at": "2026-11-28T12:00:00Z",
               "closed_at": "2026-11-28T12:00:00Z", "head": {"sha": head, "ref": "claude/x"}}  # fmt: skip
        return 200, json.dumps(doc).encode()


def test_no_github_path_is_read_twice_and_other_kind_prs_get_no_head_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.telemetry_capture import read_route

    runs = [verdict_run(PLAN_HEAD, "2026-11-28T10:00:00Z"), verdict_run(CODE_HEAD, "2026-11-28T10:00:00Z")]
    get = TwoPrs([], tip=PLAN_HEAD, verdict_runs=runs, commit_pulls={PLAN_HEAD: [7], CODE_HEAD: [8]})
    contents: list[str] = []

    def raw(_method: str, path: str, *_a: Any, **_k: Any) -> tuple[int, bytes]:
        contents.append(path)
        return 404, b""

    reg = registration.Registration("plan_critic", ROW, "0" * 64, ())
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(tool, "_github_get", get)
    monkeypatch.setattr(tool.resolve_pr, "request", raw)
    monkeypatch.setattr(tool, "make_git", lambda root: lambda *args: None)
    monkeypatch.setattr(tool.registration, "load_registration", lambda git, persona: reg)
    monkeypatch.setattr(tool.pairing, "branch_prefixes", lambda git: ("claude/",))
    monkeypatch.setattr(tool.pairing, "advisory_reader", lambda git, persona: lambda _t: "enabled")
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda root: 1)
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: type("R", (), {"named": lambda *a, **k: []})())
    monkeypatch.setattr(read_route, "content_reader", lambda profile: None)
    win = tool.window_facts("plan_critic", "2026-11-28", "2026-11-28", None)
    paths = get.paths + contents
    assert len(paths) == len(set(paths)), sorted(p for p in set(paths) if paths.count(p) > 1)
    assert any(f"ci.yml/runs?head_sha={PLAN_HEAD}" in p for p in paths)
    assert any(f"/commits/{PLAN_HEAD}/check-runs" in p for p in paths)
    assert not any(f"head_sha={CODE_HEAD}" in p or f"/commits/{CODE_HEAD}/check-runs" in p for p in paths)
    assert {pr.number: [h.sha for h in pr.heads] for pr in win.prs} == {7: [PLAN_HEAD], 8: [CODE_HEAD]}
    assert any("/contents/docs/plans/PLAN-x.yaml" in p for p in contents)
