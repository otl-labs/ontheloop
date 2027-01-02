"""rec-6048: the startup_failure reader (plan startup-failure-reason)."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest
import yaml

from ontheloop.paths import use_project
from scripts.ci import startup_failure_reason as sfr
from tests.fixtures.project_root import make_fixture_project

REPO = "otl-labs/ontheloop"
SHA = "a" * 40
ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "startup_failure_reason"


def suite(sid: int, slug: str = "github-actions", conclusion: str | None = "startup_failure") -> dict[str, Any]:
    return {"id": sid, "app": {"slug": slug}, "conclusion": conclusion, "head_sha": SHA}


def run_row(rid: int, sid: int, event: str = "pull_request_target") -> dict[str, Any]:
    return {
        "id": rid,
        "check_suite_id": sid,
        "path": ".github/workflows/x.yml",
        "event": event,
        "conclusion": "startup_failure",
        "html_url": f"https://github.com/{REPO}/actions/runs/{rid}",
    }


def fake(suites: list[dict[str, Any]], runs: list[dict[str, Any]], pr_sha: str = SHA, total_runs: int | None = None) -> Any:
    def get(path: str) -> Any:
        if path.startswith(f"/repos/{REPO}/pulls/"):
            return {"head": {"sha": pr_sha}}
        if "/check-suites" in path:
            return {"total_count": len(suites), "check_suites": suites}
        if "/actions/runs" in path:
            page_runs = runs if path.endswith("&page=1") else []
            return {"total_count": len(runs) if total_runs is None else total_runs, "workflow_runs": page_runs}
        raise AssertionError(path)

    return get


def test_startup_failure_suite_is_listed_with_run_url_and_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    get = fake([suite(1, conclusion="success"), suite(2)], [run_row(20, 2)])
    assert sfr.run(["--sha", SHA, "--repo", REPO], get) == 1
    out = capsys.readouterr().out
    assert (
        f"STARTUP_FAILURE run=20 workflow=.github/workflows/x.yml event=pull_request_target url=https://github.com/{REPO}/actions/runs/20"
        in out
    )
    assert "WebFetch" in out and "startup_failure runs: 1" in out


def test_pull_request_target_gets_inferred_hint_and_other_events_none(capsys: pytest.CaptureFixture[str]) -> None:
    get = fake([suite(2), suite(3)], [run_row(20, 2), run_row(30, 3, event="push")])
    sfr.run(["--sha", SHA, "--repo", REPO], get)
    out = capsys.readouterr().out
    assert "hint (inferred, not the reason):" in out and "rec-6037" in out
    assert out.count("hint: none") == 1


def test_unlisted_run_is_still_reported_and_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    assert sfr.run(["--sha", SHA, "--repo", REPO], fake([suite(2)], [])) == 1
    out = capsys.readouterr().out
    assert "run unlisted" in out and "10 minutes" in out and "startup_failure runs: 1" in out


def test_no_startup_failure_exits_0(capsys: pytest.CaptureFixture[str]) -> None:
    assert sfr.run(["--sha", SHA, "--repo", REPO], fake([suite(1, conclusion="success")], [])) == 0
    assert "startup_failure runs: 0" in capsys.readouterr().out


def test_incomplete_or_failed_read_exits_2() -> None:
    def failing(path: str) -> Any:
        raise sfr.ReadError("boom")

    assert sfr.run(["--sha", SHA, "--repo", REPO], failing) == 2
    short = fake([suite(2)], [run_row(20, 2)], total_runs=5)
    assert sfr.run(["--sha", SHA, "--repo", REPO], short) == 2

    def bad_shape(path: str) -> Any:
        return {"oops": 1}

    assert sfr.run(["--sha", SHA, "--repo", REPO], bad_shape) == 2


def test_pr_resolves_head_sha() -> None:
    seen: list[str] = []
    inner = fake([suite(2)], [run_row(20, 2)], pr_sha="b" * 40)

    def get(path: str) -> Any:
        seen.append(path)
        return inner(path)

    assert sfr.run(["--pr", "7", "--repo", REPO], get) == 1
    assert any("/pulls/7" in p for p in seen) and any("b" * 40 in p for p in seen)


def test_recorded_366f5dd1_lists_run_47410479545(capsys: pytest.CaptureFixture[str]) -> None:
    suites = json.loads((FIX / "check_suites_366f5dd1.json").read_text(encoding="utf-8"))
    runs = json.loads((FIX / "runs_366f5dd1.json").read_text(encoding="utf-8"))

    def get(path: str) -> Any:
        return suites if "/check-suites" in path else runs

    assert sfr.run(["--sha", "366f5dd143ab6a8c908f61c4364ae5837d1fe7d5"], get) == 1  # pragma: allowlist secret
    out = capsys.readouterr().out
    assert "run=47410479545" in out and "terraform-plan-trusted.yml" in out and "startup_failure runs: 1" in out


def test_git_ops_ci_green_comment_names_the_reader() -> None:
    doc = yaml.safe_load((ROOT / "docs/contracts/git-ops.yaml").read_text(encoding="utf-8"))
    text = " ".join(doc["push_pr_ci_merge_flow"]["wake_signals"]["ci_green_comment"].split())
    assert "get_check_runs" in text
    assert "scripts.ci.startup_failure_reason --pr" in text and "WebFetch" in text and "exit 2" in text


class _Resp(io.BytesIO):
    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *a: object) -> None:
        return None


def test_http_get_returns_json_and_maps_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sfr.urllib.request, "urlopen", lambda req, timeout: _Resp(b'{"a": 1}'))
    assert sfr.http_get("/x") == {"a": 1}
    monkeypatch.setattr(sfr.urllib.request, "urlopen", lambda req, timeout: _Resp(b"not json"))
    with pytest.raises(sfr.ReadError):
        sfr.http_get("/x")

    def http_error(req: object, timeout: float) -> None:
        raise urllib.error.HTTPError("u", 403, "no", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(sfr.urllib.request, "urlopen", http_error)
    with pytest.raises(sfr.ReadError, match="403"):
        sfr.http_get("/x")

    def url_error(req: object, timeout: float) -> None:
        raise urllib.error.URLError("down")

    monkeypatch.setattr(sfr.urllib.request, "urlopen", url_error)
    with pytest.raises(sfr.ReadError):
        sfr.http_get("/x")

    def timed_out(req: object, timeout: float) -> None:
        raise TimeoutError("slow")

    monkeypatch.setattr(sfr.urllib.request, "urlopen", timed_out)
    with pytest.raises(sfr.ReadError):
        sfr.http_get("/x")


def test_main_and_paging_and_missing_head(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sfr, "http_get", lambda path: {"total_count": 0, "check_suites": []})
    monkeypatch.setattr(sfr.sys, "argv", ["x", "--sha", SHA])
    assert sfr.main() == 0
    pages: list[str] = []

    def paged(path: str) -> Any:
        pages.append(path)
        n = 150
        start = 0 if path.endswith("&page=1") else 100
        return {"total_count": n, "check_suites": [suite(i, conclusion="success") for i in range(start, min(n, start + 100))]}

    assert len(sfr._paged(paged, "/p", "check_suites")) == 150 and len(pages) == 2
    with pytest.raises(sfr.ReadError):
        sfr.head_sha_of_pr(lambda p: {"head": {}}, REPO, 1)
    with pytest.raises(sfr.ReadError):
        sfr._paged(lambda p: {"total_count": 3, "check_suites": []}, "/p", "check_suites")


def test_without_a_repository_name_the_reason_is_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    with use_project(make_fixture_project(tmp_path)):
        assert sfr.run(["--sha", SHA], fake([], [])) == 2
    err = capsys.readouterr().err
    assert "nothing read" in err and "ports.change_surface.github.repository" in err
