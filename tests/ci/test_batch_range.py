"""Unit tests for scripts/ci/batch_range.py (PLAN-batched-main-validate-vehicle): temp git chain, fake GitHub API."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.ci import batch_range as br
from scripts.ci import last_green as lg
from scripts.ci.deploy_gate import FULL_TIER_JOB, FULL_TIER_STEP, GateError, Git

REPO_ROOT = Path(__file__).resolve().parents[2]
T0 = 1_780_000_000
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
SRC, PLANS = "src", "docs/plans"


def git(root: Path, *args: str, when: int | None = None) -> str:
    env = {**_ENV, "PATH": "/usr/bin:/bin"}
    if when is not None:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = f"{when} +0000"
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True, env=env).stdout.strip()


def make_chain(root: Path, kinds: list[str]) -> list[str]:
    """One squash-shaped commit per kind (src or plans), 1000 s apart from T0; origin/main points at the tip."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    shas = []
    for i, kind in enumerate(kinds):
        rel = f"{SRC}/f{i}.py" if kind == SRC else f"{PLANS}/p{i}.yaml"
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(f"x = {i}\n", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", f"c{i}", when=T0 + 1000 * i)
        shas.append(git(root, "rev-parse", "HEAD"))
    git(root, "update-ref", "refs/remotes/origin/main", shas[-1])
    return shas


def job(kind: str, jid: int, start: int = 0, end: int = 600, step_end: int | None = None) -> dict[str, Any]:
    """kind: success | failed | plans_only | timeout | frozen | step_cancelled | pending_cancel | running."""
    iso = lambda s: f"2026-12-01T00:{s // 60:02d}:{s % 60:02d}Z"  # noqa: E731
    step = {
        "name": FULL_TIER_STEP,
        "status": "completed",
        "conclusion": "success",
        "started_at": iso(start),
        "completed_at": iso(step_end or end),
    }
    base = {"id": jid, "name": FULL_TIER_JOB, "runner_id": 7, "started_at": iso(start), "completed_at": iso(end)}
    base["created_at"] = iso(start)
    if kind == "plans_only":
        step.update(conclusion="skipped")
    elif kind == "failed":
        step.update(conclusion="failure")
        base["conclusion"] = "failure"
    elif kind == "timeout":
        step.update(conclusion="cancelled")
        base["conclusion"] = "cancelled"
    elif kind == "frozen":
        step.update(status="in_progress", conclusion=None, completed_at=None)
        base["conclusion"] = "cancelled"
    elif kind == "step_cancelled":
        step.update(conclusion="cancelled")
        base["conclusion"] = "success"
    elif kind == "pending_cancel":
        return {**base, "runner_id": None, "conclusion": "cancelled", "steps": []}
    elif kind == "running":
        step.update(status="in_progress", conclusion=None, completed_at=None)
        base["conclusion"] = None
    else:
        base["conclusion"] = "success"
    range_step = {"name": br.RANGE_STEP, "status": "completed", "conclusion": "success"}
    range_step.update(started_at=iso(start), completed_at=iso(start))
    return {**base, "steps": [range_step, step]}


class FakeApi:
    """runs: sha -> list of {id, run_attempt, jobs: {attempt: job}}; extras raise or serve annotations and artifacts."""

    def __init__(self, runs: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.runs = runs or {}
        self.notes: dict[int, list[dict[str, str]]] = {}
        self.artifacts: dict[int, list[str]] = {}
        self.closure: dict[int, list[dict[str, Any]]] = {}
        self.raise_on: tuple[str, Exception] | None = None
        self.calls: list[str] = []

    def add(
        self, sha: str, run_id: int, kind: str, attempt: int = 1, prior: str | None = None, **times: int
    ) -> dict[str, Any]:
        jobs = {attempt: job(kind, run_id * 10 + attempt, **times)}
        if prior:
            jobs[1] = job(prior, run_id * 10 + 1, **times)
        run = {
            "id": run_id,
            "head_sha": sha,
            "run_attempt": attempt,
            "created_at": f"2026-12-01T00:{run_id:02d}:00Z",
            "jobs": jobs,
        }
        self.runs.setdefault(sha, []).append(run)
        return run

    def rerun(self, run_id: int, kind: str, start: int, end: int) -> None:
        run = self._run(run_id)
        run["run_attempt"] += 1
        run["jobs"][run["run_attempt"]] = job(kind, run_id * 10 + run["run_attempt"], start=start, end=end)

    def _run(self, run_id: int) -> dict[str, Any]:
        return next(r for rs in self.runs.values() for r in rs if r["id"] == run_id)

    def get(self, path: str) -> Any:
        self.calls.append(path)
        if self.raise_on and self.raise_on[0] in path:
            raise self.raise_on[1]
        if path.startswith("commits/"):
            return []
        if path.startswith("actions/workflows/ci.yml/runs"):
            if "head_sha=" in path:
                sha = path.split("head_sha=")[1].split("&")[0]
                if "event=push" not in path:
                    return {"workflow_runs": []}
                return {"workflow_runs": [{k: v for k, v in r.items() if k != "jobs"} for r in self.runs.get(sha, [])]}
            if "page=1" not in path:
                return {"workflow_runs": []}
            allr = [r for rs in self.runs.values() for r in rs]
            return {"workflow_runs": [{k: v for k, v in r.items() if k != "jobs"} for r in allr]}
        if path.startswith("check-runs/"):
            return self.notes.get(int(path.split("/")[1]), [])
        parts = path.split("?")[0].split("/")
        run = self._run(int(parts[2]))
        if parts[3] == "artifacts":
            return {"artifacts": [{"name": n} for n in self.artifacts.get(run["id"], [])]}
        attempt = int(parts[4]) if parts[3] == "attempts" else run["run_attempt"]
        jobs = [run["jobs"][attempt]] + self.closure.get(run["id"], [])
        return {"jobs": jobs}


def resolve(api: FakeApi, root: Path, head: str, now: float = T0 + 10**6) -> dict[str, Any]:
    return br.resolve(api, Git(str(root)), head, now)


def test_prev_is_nearest_started_ancestor(tmp_path: Path) -> None:
    shas = make_chain(tmp_path, [SRC] * 5)
    api = FakeApi()
    api.add(shas[0], 1, "success")
    api.add(shas[1], 2, "success")
    api.add(shas[2], 3, "pending_cancel")
    api.add(shas[3], 4, "pending_cancel")
    rec = resolve(api, tmp_path, shas[4])
    assert rec["prev"] == shas[1] and rec["commits"] == shas[2:] and rec["range_status"] == "resolved"
    assert list(rec) == list(br.RECORD_FIELDS) and rec["alarm_fields"] == "readable"


def test_prev_passes_over_a_run_still_in_flight(tmp_path: Path) -> None:
    """A re-run attempt sits outside the group and can still abort, so it is never the batch's prev."""
    shas = make_chain(tmp_path, [SRC] * 4)
    api = FakeApi()
    api.add(shas[0], 1, "success")
    api.add(shas[1], 2, "running", attempt=2, prior="failed")
    api.add(shas[2], 3, "pending_cancel")
    rec = resolve(api, tmp_path, shas[3])
    assert rec["prev"] == shas[0] and rec["commits"] == shas[1:] and rec["range_status"] == "resolved"


def test_unresolved_prev_widens_to_last_green(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shas = make_chain(tmp_path, [SRC] * 4)
    api = FakeApi()
    api.add(shas[1], 2, "success")
    monkeypatch.setattr(lg, "resolve_prev", lambda *a, **k: None)
    rec = resolve(api, tmp_path, shas[3])
    assert rec["prev"] == shas[1] and rec["range_status"] == "widened" and rec["commits"] == shas[2:]


def test_neither_resolves_exits_red_never_head_parent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shas = make_chain(tmp_path, [SRC] * 3)
    env, out = tmp_path / "env", tmp_path / "out.json"
    monkeypatch.setenv("GITHUB_ENV", str(env))
    monkeypatch.setenv("GITHUB_SHA", shas[2])
    rc = br.cmd_resolve(argparse.Namespace(out=str(out)), FakeApi(), Git(str(tmp_path)))
    assert rc == 1
    assert json.loads(out.read_text())["range_status"] == "unresolved"
    assert not env.exists() or "FULL_TIER_PREV" not in env.read_text()


def test_alarm_field_read_error_keeps_exit_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    shas = make_chain(tmp_path, [SRC] * 3)
    api = FakeApi()
    api.add(shas[0], 1, "success")
    for exc in (GateError("403 forbidden"), KeyError("k"), IndexError("i"), AttributeError("a")):

        def boom(*a: Any, _e: Exception = exc, **k: Any) -> Any:
            raise _e

        monkeypatch.setattr(lg, "last_green_sha", boom)
        out = tmp_path / f"{type(exc).__name__}.json"
        monkeypatch.setenv("GITHUB_SHA", shas[2])
        assert br.cmd_resolve(argparse.Namespace(out=str(out)), api, Git(str(tmp_path))) == 0
        rec = json.loads(out.read_text())
        assert rec["prev"] == shas[0] and rec["commits"] == shas[1:] and rec["alarm_fields"] == "unreadable"
        assert rec["last_green"] is None and rec["aborted"] == [] and rec["oldest_uncovered"] is None
        assert rec["oldest_uncovered_age_s"] is None
    assert "::warning title=full-tier-range::" in capsys.readouterr().out


def test_aborted_lists_started_then_timed_out_or_cancelled(tmp_path: Path) -> None:
    shas = make_chain(tmp_path, [SRC] * 7)
    api = FakeApi()
    api.add(shas[0], 1, "success")
    api.add(shas[1], 2, "timeout")
    api.add(shas[2], 3, "step_cancelled")
    api.add(shas[3], 4, "pending_cancel")
    api.add(shas[4], 5, "frozen")
    api.add(shas[5], 6, "success")
    rec = resolve(api, tmp_path, shas[6])
    assert rec["prev"] == shas[5]
    rec = resolve(api, tmp_path, shas[5])
    assert rec["prev"] == shas[0] and rec["aborted"] == [shas[1], shas[2], shas[4]]


def test_oldest_uncovered_age_counts_from_first_commit_after_last_green(tmp_path: Path) -> None:
    shas = make_chain(tmp_path, [SRC, SRC, PLANS, SRC, SRC])
    api = FakeApi()
    api.add(shas[1], 2, "success")
    now = T0 + 10**6
    rec = resolve(api, tmp_path, shas[4], now)
    assert rec["last_green"] == shas[1] and rec["oldest_uncovered"] == shas[3]
    assert rec["oldest_uncovered_age_s"] == now - (T0 + 3000)
    only_plans = make_chain(tmp_path / "b", [SRC, PLANS, PLANS])
    api2 = FakeApi()
    api2.add(only_plans[0], 1, "success")
    rec2 = resolve(api2, tmp_path / "b", only_plans[2], now)
    assert rec2["oldest_uncovered"] is None and rec2["oldest_uncovered_age_s"] is None


def test_outputs_and_env_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    shas = make_chain(tmp_path, [SRC] * 3)
    api = FakeApi()
    api.add(shas[0], 1, "success")
    out, outputs, env = tmp_path / "d" / "r.json", tmp_path / "outputs", tmp_path / "env"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    monkeypatch.setenv("GITHUB_ENV", str(env))
    monkeypatch.setenv("GITHUB_SHA", shas[2])
    assert br.cmd_resolve(argparse.Namespace(out=str(out)), api, Git(str(tmp_path))) == 0
    assert list(json.loads(out.read_text())) == list(br.RECORD_FIELDS)
    assert f"prev={shas[0]}" in outputs.read_text() and f"head={shas[2]}" in outputs.read_text()
    assert "range_status=resolved" in outputs.read_text()
    assert f"FULL_TIER_PREV={shas[0]}" in env.read_text() and "FULL_TIER_LAST_GREEN=" in env.read_text()
    assert "::notice title=full-tier-range::" in capsys.readouterr().out


def test_assert_covered_and_assert_fresh_exit_codes(tmp_path: Path) -> None:
    shas = make_chain(tmp_path, [SRC] * 4)
    api = FakeApi()
    api.add(shas[1], 2, "success")
    g = Git(str(tmp_path))

    def check(**kw: Any) -> int:
        ns = argparse.Namespace(assert_covered=kw.get("covered"), assert_fresh=kw.get("fresh"))
        return br.cmd_check(ns, api, g)

    assert check(covered=shas[0]) == 0 and check(covered=shas[1]) == 0
    assert check(covered=shas[3]) == 1
    assert check(fresh="6") == 1
    api.add(shas[3], 4, "success")
    assert check(fresh="6") == 0
    assert br.cmd_check(argparse.Namespace(assert_covered=None, assert_fresh="6"), FakeApi(), g) == 1


def test_module_imports_only_stdlib_and_ci_neighbours() -> None:
    probe = (
        "import sys, json; before = set(sys.modules); import scripts.ci.batch_range; "
        "print(json.dumps(sorted(set(sys.modules) - before)))"
    )
    new = json.loads(
        subprocess.run([sys.executable, "-c", probe], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
    )
    allowed = {
        "scripts.ci",
        "scripts.ci.batch_range",
        "scripts.ci.last_green",
        "scripts.ci.push_scope",
        "scripts.ci.deploy_gate",
        "scripts.ci_rca",
        "scripts.ci_rca.range_context",
        "scripts.history_scrub",
        "scripts.history_scrub.commit_map",
        "scripts",
    }
    extra = [m for m in new if m.split(".")[0] not in sys.stdlib_module_names and m not in allowed]
    assert not [m for m in extra if m.split(".")[0] not in ("scripts", "_distutils_hack")], extra
    assert not [m for m in extra if m.startswith("scripts") and m not in allowed], extra


def _note(prev: str, commits: int = 1) -> list[dict[str, str]]:
    return [{"title": br.NOTICE_TITLE, "message": f"range_status=resolved prev={prev} commits={commits}"}]


def _observe(api: FakeApi, root: Path, capsys: pytest.CaptureFixture, **kw: Any) -> tuple[int, str]:
    ns = argparse.Namespace(since="2026-12-01T00:00:00Z", until="2026-12-02T00:00:00Z", first=False, baseline=False)
    for k, v in kw.items():
        setattr(ns, k, v)
    rc = br.cmd_observe(ns, api, Git(str(root)))
    return rc, capsys.readouterr().out


def test_observe_flags_overlap_and_broken_chain(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    c = make_chain(tmp_path, [SRC, SRC, PLANS, SRC, SRC, SRC, SRC])
    api = FakeApi()
    api.add(c[1], 1, "success", start=0, end=600)
    api.add(c[2], 2, "plans_only", start=700, end=720)
    api.add(c[3], 3, "timeout", start=800, end=1400)
    api.add(c[4], 4, "pending_cancel")
    api.add(c[5], 5, "success", start=1500, end=2100)
    api.notes[51] = _note(c[1], 4)
    api.notes[11] = _note(c[0])
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 0 and "max_overlap=1" in out and "prev_chain_ok=True" in out
    assert "started=2 plans_only_runs=1 aborted_runs=1" in out and "batched_out=1" in out
    assert "multi_merge_run run=5 commits=4 full_tier=success" in out and "largest_batch=4" in out
    assert f"aborted_run run=3 head={c[3]}" in out and "items=5 passed=5 red=0 unaccounted=0" in out
    api.notes[51] = _note(c[3], 4)
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 1 and "prev_chain_ok=False" in out
    api.notes[51] = _note(c[1], 4)
    api.add(c[6], 6, "success", start=1600, end=2000)
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 1 and "max_overlap=2" in out
    rc, out = _observe(api, tmp_path, capsys, baseline=True)
    assert rc == 0 and "SHORTFALL" in out


def test_observe_ignores_rerun_attempts_in_the_chain(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """The expected prev is what a settled read saw while the range step ran, re-run attempts included."""
    c = make_chain(tmp_path, [SRC] * 4)

    def observe(prev: str, first: str, rerun: tuple[str, int, int] | None, at: int = 1500) -> tuple[int, str]:
        api = FakeApi()
        api.add(c[1], 1, "success", start=0, end=600)
        api.add(c[2], 2, first, start=700, end=1300)
        if rerun:
            api.rerun(2, *rerun)
        api.add(c[3], 3, "success", start=at, end=2100)
        api.notes.update({11: _note(c[0]), 21: _note(c[1]), 22: _note(c[1]), 31: _note(prev)})
        return _observe(api, tmp_path, capsys)

    rc, out = observe(c[1], "failed", ("success", 1400, 2000))
    assert rc == 0 and f"chain_moved run=3 recorded_prev={c[1]} attempt1_prev={c[2]}" in out
    rc, out = observe(c[2], "timeout", ("success", 1310, 1490))
    assert rc == 0 and f"chain_moved run=3 recorded_prev={c[2]} attempt1_prev={c[1]}" in out
    rc, out = observe(c[2], "timeout", ("success", 1400, 2000))
    assert rc == 1 and f"chain_break run=3 recorded_prev={c[2]} expected=['{c[1]}']" in out
    rc, out = observe(c[1], "failed", None)
    assert rc == 1 and f"chain_break run=3 recorded_prev={c[1]} expected=['{c[2]}']" in out


def test_observe_reads_a_cut_off_job_without_steps_as_aborted(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    c = make_chain(tmp_path, [SRC] * 3)
    api = FakeApi()
    api.add(c[1], 1, "frozen", start=0, end=600)["jobs"][1]["steps"] = []
    api.add(c[2], 2, "success", start=700, end=1300)
    api.notes[21] = _note(c[0], 2)
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 0 and f"aborted_run run=1 head={c[1]}" in out and "started=1 plans_only_runs=0 aborted_runs=1" in out


def test_a_carried_over_copy_is_not_an_attempt() -> None:
    api = FakeApi()
    run = api.add("a1", 1, "success", start=0, end=600)
    run["run_attempt"] = 2
    run["jobs"][2] = {**run["jobs"][1], "id": 12, "created_at": "2026-12-01T00:20:00Z"}
    assert [(j["id"], j["run_attempt"]) for j in br._main_jobs(api, run)] == [(11, 1)]


def test_observe_counts_merges_no_finished_run_holds(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    c = make_chain(tmp_path, [SRC] * 6)
    api = FakeApi()
    api.add(c[1], 1, "success", start=0, end=600)
    api.add(c[3], 2, "timeout", start=700, end=1300)
    api.rerun(2, "failed", 1310, 1490)
    api.add(c[5], 3, "success", start=1500, end=2100)
    api.notes.update({11: _note(c[0]), 22: _note(c[1], 2), 31: _note(c[3], 2)})
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 0 and "items=5 passed=3 red=2 unaccounted=0" in out
    del api.notes[22]
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 1 and "prev_chain_ok=True" in out and "unaccounted=2" in out
    assert f"unaccounted_merge commit={c[2]}" in out and f"unaccounted_merge commit={c[3]}" in out
    git(tmp_path, "update-ref", "refs/remotes/origin/main", c[4])
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 1 and "observe=error" in out and "git fetch origin main" in out


def test_window_is_read_a_day_at_a_time(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    api = FakeApi()
    rc, _ = _observe(api, tmp_path, capsys, since="2026-12-01T00:00:00Z", until="2026-12-03T12:00:00Z", baseline=True)
    spans = [c.split("created=")[1].split("&")[0].replace("%3A", ":") for c in api.calls]
    days = ["2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z", "2026-12-03T00:00:00Z", "2026-12-03T12:00:00Z"]
    assert rc == 0 and spans == [f"{a}..{b}" for a, b in zip(days, days[1:])]
    api.get = lambda path: {"workflow_runs": [{"id": 1}] * 100}  # type: ignore[method-assign]
    rc, out = _observe(api, tmp_path, capsys)
    assert rc == 1 and "observe=error GitHub lists at most 1000 results" in out


def test_observe_first_reports_the_first_started_run(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    api = FakeApi()
    api.add("a1", 1, "plans_only")
    api.add("a2", 2, "success")
    api.notes[21] = _note("a0")
    api.artifacts[2] = ["full-tier-range"]
    api.closure[2] = [
        {"name": br.CLOSURE_JOB, "steps": [{"name": br.ALARM_STEP, "status": "completed", "conclusion": "success"}]}
    ]
    rc, out = _observe(api, tmp_path, capsys, first=True)
    assert rc == 0 and "first_run=2" in out and "range_step=success" in out and "artifact_listed=True" in out
    api.artifacts[2] = []
    rc, out = _observe(api, tmp_path, capsys, first=True)
    assert rc == 1 and "artifact_listed=False" in out
