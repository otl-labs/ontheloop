"""The soak audit of persona-verdict-gate over pull request heads (rec-6356)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import gate_audit, gate_check
from scripts.session import merge_checks

APP = 5817535
CRITIC = sorted(merge_checks.PERSONA_CLASSES)[2]
PLAN = "docs/plans/PLAN-x.yaml"
IN_WINDOW = "2026-12-10T00:00:00Z"
ARGS = ["--since", "2026-12-01T00:00:00Z", "--until", "2026-12-31T00:00:00Z"]


def _sha(n: int) -> str:
    return f"{n:040d}"


def _gate(sha: str, conclusion: str, summary: str | None, app: int = APP) -> dict[str, Any]:
    run = {"name": gate_check.CHECK_NAME, "app": {"id": app}, "head_sha": sha, "status": "completed", "conclusion": conclusion}
    return {**run, "output": {"summary": summary}, "started_at": "2026-12-10T00:00:00Z", "id": 1}


def _pull(n: int, login: str = "human", state: str = "open", closed_at: str | None = None, updated: str = IN_WINDOW) -> dict:
    return {
        "number": n,
        "head": {"sha": _sha(n)},
        "user": {"login": login},
        "state": state,
        "closed_at": closed_at,
        "updated_at": updated,
    }


def _titled(n: int, status: str, conclusion: str | None, updated: str = "2026-12-11T00:00:00Z") -> dict[str, Any]:
    return {
        "display_title": f"persona-verdict pull_request {_sha(n)}",
        "status": status,
        "conclusion": conclusion,
        "created_at": "2026-12-10T00:00:00Z",
        "updated_at": updated,
    }


NONE_LINE = gate_check.line({"applicable": [], "refusal": None})
REFUSED_LINE = gate_check.line({"applicable": [], "refusal": "x"})
CRITIC_LINE = gate_check.line({"applicable": [CRITIC], "refusal": None})


class Fake:
    def __init__(self) -> None:
        self.pulls = [
            _pull(1),
            _pull(2, "dependabot[bot]"),
            _pull(3),
            _pull(4),
            _pull(5),
            _pull(6),
            _pull(7, state="closed", closed_at="2026-12-10T12:00:00Z"),
            _pull(8),
            _pull(9),
            _pull(10, updated="2026-11-01T00:00:00Z"),
        ]
        self.files = {1: [PLAN], 2: ["scripts/x.py"], 3: ["scripts/x.py", PLAN]}
        self.dates = {4: "2026-11-15T00:00:00Z"}
        self.checks: dict[int, list[dict[str, Any]]] = {
            1: [_gate(_sha(1), "success", "ok\n" + NONE_LINE)],
            2: [_gate(_sha(2), "failure", "no\n" + REFUSED_LINE), _gate(_sha(2), "success", "other app", app=1)],
            8: [_gate(_sha(8), "success", "ok\n" + CRITIC_LINE)],
            9: [_gate(_sha(9), "success", "no machine line")],
        }
        self.runs = [_titled(5, "in_progress", None), _titled(6, "completed", "failure"), _titled(7, "completed", "success")]
        self.short = False
        self.calls: list[str] = []

    @staticmethod
    def _slice(rows: list[Any], path: str) -> list[Any]:
        size = int(re.search(r"per_page=(\d+)", path).group(1))  # type: ignore[union-attr]
        page = int(re.search(r"[?&]page=(\d+)", path).group(1))  # type: ignore[union-attr]
        return rows[(page - 1) * size : page * size]

    def __call__(self, path: str) -> Any:
        self.calls.append(path)
        sha = path.split("/commits/")[1].split("/")[0].split("?")[0] if "/commits/" in path else ""
        n = int(sha) if sha else 0
        if "/pulls?" in path:
            return self._slice(self.pulls, path)
        if "/pulls/" in path:
            number = int(path.split("/pulls/")[1].split("/")[0])
            rows = [{"filename": f, "status": "modified"} for f in self.files.get(number, ["scripts/x.py"])]
            return self._slice(rows, path)
        if "/actions/workflows/" in path:
            return {"workflow_runs": self._slice(self.runs, path)}
        if "/check-runs" in path:
            rows = self.checks.get(n, [])
            return {"total_count": len(rows) + (1 if self.short else 0), "check_runs": self._slice(rows, path)}
        return {"commit": {"committer": {"date": self.dates.get(n, IN_WINDOW)}}}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Fake:
    instance = Fake()
    monkeypatch.setattr(gate_audit, "api", instance)
    monkeypatch.setattr(gate_audit, "PAGE", 3)
    config = tmp_path / "config.yaml"
    config.write_text(
        "settings:\n  - id: gates.verdict_app.app_id\n    defaults: {local: %d, cloud: %d}\n" % (APP, APP), encoding="utf-8"
    )
    monkeypatch.setattr(gate_audit, "CONFIG", config)
    return instance


def test_audit_counts_classes_and_flags_absent_or_inconsistent_gates(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    assert gate_audit.main(ARGS) == 0
    lines = capsys.readouterr().out.splitlines()
    prefix = [re.sub(r" head=\S+", "", line) for line in lines[:-2]]
    assert prefix == [
        "pr=1 author=human class=plan state=delivered gate=success consistent=yes",
        "pr=2 author=dependabot[bot] class=code state=delivered gate=failure consistent=yes",
        "pr=3 author=human class=mixed state=missing gate=absent consistent=n/a",
        "pr=5 author=human class=code state=pending gate=absent consistent=n/a",
        "pr=6 author=human class=code state=red gate=absent consistent=n/a",
        "pr=7 author=human class=code state=closed gate=absent consistent=n/a",
        "pr=8 author=human class=code state=delivered gate=success consistent=no",
        "pr=9 author=human class=code state=delivered gate=success consistent=no",
    ]
    assert lines[-2] == "heads=8 delivered=4 red=1 pending=1 closed=1 missing=1 inconsistent=2"
    assert lines[-1] == "classes plan=1 code=6 mixed=1 dependabot=1 failure=1"
    assert any("page=2" in c for c in fake.calls)


def test_a_file_list_at_the_cap_is_code_and_a_missing_titled_run_stays_missing(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gate_audit, "FILE_CAP", 1)
    fake.files[1] = [PLAN]
    fake.pulls = [_pull(1)]
    fake.checks = {}
    fake.runs = []
    assert gate_audit.main(ARGS) == 0
    out = capsys.readouterr().out
    assert "class=code state=missing" in out and "heads=1 delivered=0 red=0 pending=0 closed=0 missing=1" in out


def test_a_short_check_run_read_or_an_unreadable_list_exits_one(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.short = True
    assert gate_audit.main(ARGS) == 1
    assert "short of total_count" in capsys.readouterr().err
    monkeypatch.setattr(
        gate_audit, "api", lambda path: {"total_count": 1, "check_runs": "x"} if "check-runs" in path else fake(path)
    )
    fake.short = False
    assert gate_audit.main(ARGS) == 1
    monkeypatch.setattr(gate_audit, "api", lambda path: {"not": "a list"})
    assert gate_audit.main(ARGS) == 1


def test_no_app_id_or_a_bad_window_exits_one(fake: Fake, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    empty = tmp_path / "empty.yaml"
    empty.write_text("settings: []\n")
    monkeypatch.setattr(gate_audit, "CONFIG", empty)
    assert gate_audit.main(ARGS) == 1
    monkeypatch.setattr(gate_audit, "CONFIG", tmp_path / "missing.yaml")
    assert gate_audit.main(ARGS) == 1
    assert gate_audit.main(["--since", "not a time", "--until", "x"]) == 1


def test_the_gh_reader_returns_json_or_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def runner(code: int, out: str) -> Any:
        return lambda *a, **k: subprocess.CompletedProcess(a, code, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", runner(0, json.dumps({"a": 1})))
    assert gate_audit.api("/repos/x") == {"a": 1}
    monkeypatch.setattr(subprocess, "run", runner(1, ""))
    with pytest.raises(gate_audit.ReadError, match="failed"):
        gate_audit.api("/repos/x")
    monkeypatch.setattr(subprocess, "run", runner(0, "not json"))
    with pytest.raises(gate_audit.ReadError, match="no JSON"):
        gate_audit.api("/repos/x")


AGENT = 4242
CODE_REVIEWER = sorted(merge_checks.PERSONA_CLASSES)[0]
AWAIT_LINE = gate_check.line({"applicable": [CRITIC], "awaited": [CODE_REVIEWER], "refusal": None})
MERGED = "2026-12-10T01:00:00Z"


def _finished(run: dict[str, Any], at: str) -> dict[str, Any]:
    return {**run, "completed_at": at}


def _persona(n: int, persona: str, at: str) -> dict[str, Any]:
    name = merge_checks.persona_check_name(persona)
    run = {"name": name, "app": {"id": APP}, "head_sha": _sha(n), "status": "completed", "conclusion": "failure"}
    return _finished(run, at)


def test_merges_flag_reports_a_merge_before_a_routed_persona_finished(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before, after = "2026-12-10T00:30:00Z", "2026-12-10T02:00:00Z"
    fake.pulls = [{**_pull(n, state="closed"), "merged_at": MERGED} for n in range(31, 37)]
    fake.pulls.append({**_pull(37, state="closed"), "merged_at": "2026-11-20T00:00:00Z"})
    fake.pulls.append({**_pull(38, state="closed"), "merged_at": MERGED})
    fake.dates = {38: "2026-11-15T00:00:00Z"}

    def gate(n: int, at: str) -> dict[str, Any]:
        return _finished(_gate(_sha(n), "success", "ok\n" + AWAIT_LINE), at)

    def both(n: int, at: str = before) -> list[dict[str, Any]]:
        return [_persona(n, CRITIC, before), _persona(n, CODE_REVIEWER, at)]

    fake.checks = {
        31: [gate(31, before), *both(31)],
        32: [gate(32, after), *both(32)],
        33: [*both(33)],
        34: [gate(34, before), *both(34, after)],
        35: [gate(35, before), _persona(35, CODE_REVIEWER, before)],
        36: [_finished(_gate(_sha(36), "success", "no machine line"), before)],
        38: [],
    }
    merged_by = {33: AGENT}
    reads = fake.__call__

    def api(path: str) -> Any:
        if re.search(r"/pulls/\d+$", path):
            n = int(path.rsplit("/", 1)[1])
            return {"merged_by": {"id": merged_by.get(n, 1), "login": f"u{n}"}}
        return reads(path)

    monkeypatch.setattr(gate_audit, "api", api)
    assert gate_audit.main(ARGS) == 0
    assert "merged_early" not in capsys.readouterr().out

    config = gate_audit.CONFIG
    with config.open("a", encoding="utf-8") as handle:
        handle.write("  - id: gates.agent_user.id\n    defaults: {local: %d, cloud: %d}\n" % (AGENT, AGENT))
    assert gate_audit.main([*ARGS, "--merges"]) == 0
    lines = [re.sub(r" head=\S+", "", x) for x in capsys.readouterr().out.splitlines() if x.startswith("merged_early")]
    assert lines == [
        "merged_early pr=32 by=u32 who=other reason=no_green_gate",
        "merged_early pr=33 by=u33 who=agent reason=no_green_gate",
        f"merged_early pr=34 by=u34 who=other reason=unfinished:{CODE_REVIEWER}",
        f"merged_early pr=35 by=u35 who=other reason=unfinished:{CRITIC}",
        "merged_early pr=36 by=u36 who=other reason=gate_unreadable",
        "merged_early pr=38 by=u38 who=other reason=no_green_gate",
        "merged_early agent=1 other=5 merged=7",
    ]


def test_merges_flag_without_an_agent_row_exits_one(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    assert gate_audit.main([*ARGS, "--merges"]) == 1
    assert "no agent user id" in capsys.readouterr().err


def test_a_head_with_an_unfinished_check_run_reads_pending(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    running = {"name": "pr-validate", "status": "in_progress", "conclusion": None, "head_sha": _sha(3)}
    fake.pulls = [_pull(3), _pull(6)]
    fake.checks = {3: [running], 6: [{**running, "head_sha": _sha(6)}]}
    assert gate_audit.main(ARGS) == 0
    out = capsys.readouterr().out
    assert "pr=3 " in out and "heads=2 delivered=0 red=1 pending=1 closed=0 missing=0" in out
