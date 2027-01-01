"""The approval page: one plan gives one page in both jobs, another plan is refused, and a late run or a second attempt is
stopped first."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.ci import approval_page, waiting_apply
from tests.ci.approval_page_fixtures import MIXED, ROOT, change, stub_env, write_plan

REPO = "otl-labs/ontheloop"
ME = 500


def _run(run_id: int, **changes: Any) -> dict[str, Any]:
    run = {"id": run_id, "event": "push", "head_branch": "main", "status": "completed", "conclusion": "success"}
    return {**run, "html_url": f"https://x/actions/runs/{run_id}", **changes}


def _api(*pages: list[dict[str, Any]]) -> tuple[approval_page.Api, list[str]]:
    asked: list[str] = []

    def api(path: str) -> Any:
        asked.append(path)
        page = int(path.rsplit("page=", 1)[1])
        return {"workflow_runs": pages[page - 1] if page <= len(pages) else []}

    return api, asked


def test_a_run_that_is_the_newest_keeps_its_place() -> None:
    api, asked = _api([_run(ME, status="in_progress", conclusion=None), _run(499), _run(498, conclusion="failure")])
    approval_page.refuse_out_of_order(api, REPO, ME)
    assert asked == [f"/repos/{REPO}/actions/workflows/terraform-apply-sandbox.yml/runs?per_page=100&page=1"]


def test_a_run_that_a_newer_applied_run_has_overtaken_is_refused() -> None:
    api, _ = _api([_run(501), _run(ME, status="in_progress", conclusion=None)])
    with pytest.raises(approval_page.Refused, match="runs/501"):
        approval_page.refuse_out_of_order(api, REPO, ME)


@pytest.mark.parametrize(
    ("newer", "refused"),
    [
        (_run(501), True),
        (_run(501, event="workflow_dispatch"), True),
        (_run(501, event="pull_request"), False),
        (_run(501, head_branch="feature"), False),
        (_run(501, conclusion="failure"), False),
        (_run(501, conclusion="cancelled"), False),
        (_run(501, status="waiting", conclusion=None), False),
        (_run(501, status="queued", conclusion=None), False),
        (_run(ME), False),
        (_run(499), False),
    ],
)
def test_only_a_newer_apply_run_of_main_that_succeeded_counts(newer: dict[str, Any], refused: bool) -> None:
    assert bool(waiting_apply.newer_applied_run_url([newer], ME)) is refused


def test_the_listing_is_read_down_to_this_run_and_no_further() -> None:
    newer = [_run(900 - i, event="pull_request") for i in range(100)]
    api, asked = _api(newer, [_run(ME + 1, conclusion="failure"), _run(ME, conclusion=None), _run(400)], [_run(300)])
    approval_page.refuse_out_of_order(api, REPO, ME)
    assert len(asked) == 2
    api, asked = _api(newer, [_run(ME + 1), _run(ME, conclusion=None)])
    with pytest.raises(approval_page.Refused):
        approval_page.refuse_out_of_order(api, REPO, ME)


def test_a_run_that_cannot_find_its_place_is_refused() -> None:
    pages = [[_run(10_000 - 100 * p - i, event="pull_request") for i in range(100)] for p in range(approval_page.PAGES)]
    api, asked = _api(*pages)
    with pytest.raises(approval_page.Refused, match="order is unknown"):
        approval_page.refuse_out_of_order(api, REPO, ME)
    assert len(asked) == approval_page.PAGES
    with pytest.raises(approval_page.Refused, match="no id"):
        approval_page.refuse_out_of_order(_api([])[0], REPO, 0)


def _this_run(monkeypatch: pytest.MonkeyPatch, api: approval_page.Api, attempt: str | None = "1") -> None:
    monkeypatch.setenv("GITHUB_RUN_ID", str(ME))
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)
    if attempt is not None:
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", attempt)
    monkeypatch.setattr(approval_page, "_github", lambda _token: api)


@pytest.mark.parametrize(
    "answer", [{}, {"workflow_runs": [{}]}, {"workflow_runs": [{"id": "x"}]}, {"workflow_runs": None}, []]
)
def test_an_unreadable_run_listing_refuses_the_order_check(answer: Any, monkeypatch, capsys) -> None:
    _this_run(monkeypatch, lambda _path: answer)
    assert approval_page.main(["order"]) == 1
    captured = capsys.readouterr()
    assert "APPROVAL_PAGE_REFUSED" in captured.err and "APPLY_ORDER_HELD" not in captured.out


def test_the_order_check_says_when_it_held(monkeypatch, capsys) -> None:
    api, asked = _api([_run(ME, conclusion=None)])
    _this_run(monkeypatch, api)
    assert approval_page.main(["order"]) == 0
    assert capsys.readouterr().out == "APPLY_ORDER_HELD\n"
    assert len(asked) == 1 and asked[0].startswith(f"/repos/{REPO}/actions/workflows/")


@pytest.mark.parametrize("attempt", ["2", "3", "10", "01", "", "x", None])
def test_a_second_attempt_plans_and_applies_nothing(attempt: str | None, monkeypatch, capsys) -> None:
    api, asked = _api([_run(ME, conclusion=None)])
    _this_run(monkeypatch, api, attempt)
    assert approval_page.main(["order"]) == 1
    captured = capsys.readouterr()
    assert "a run plans and applies once" in captured.err and "APPLY_ORDER_HELD" not in captured.out and asked == []


def _made(tmp_path: Path, verdict: str) -> list[str]:
    return ["--root", str(tmp_path), "--plan-json", str(tmp_path / "plan.json"), "--verdict", verdict]


def _shown(tmp_path: Path, monkeypatch, capsys, verdict: str = "BLOCKED") -> str:
    for key, value in stub_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    write_plan(tmp_path, MIXED)
    assert approval_page.main(["show", *_made(tmp_path, verdict), "--out", str(tmp_path / "page.md")]) == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith("page_sha256=") and "\n" not in line
    assert approval_page.sha256((tmp_path / "page.md").read_bytes()) == line.split("=", 1)[1]
    return line.split("=", 1)[1]


def test_the_applying_job_builds_the_same_page_from_the_same_plan(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("PAGE_SHA256", _shown(tmp_path, monkeypatch, capsys))
    assert approval_page.main(["check", *_made(tmp_path, "BLOCKED")]) == 0
    assert capsys.readouterr().out.startswith("APPROVAL_PAGE_SAME ")


@pytest.mark.parametrize("what", ["another verdict", "another plan", "one more change", "no page hash", "another hash"])
def test_a_page_that_is_not_this_plans_is_refused(tmp_path: Path, monkeypatch, capsys, what: str) -> None:
    shown = _shown(tmp_path, monkeypatch, capsys)
    monkeypatch.setenv("PAGE_SHA256", {"no page hash": "", "another hash": "0" * 64}.get(what, shown))
    if what == "another plan":
        write_plan(tmp_path, MIXED[:-2])
    if what == "one more change":
        write_plan(tmp_path, [*MIXED, change("aws_iam_policy.extra", "aws_iam_policy", ["create"])])
    verdict = "PASS" if what == "another verdict" else "BLOCKED"
    assert approval_page.main(["check", *_made(tmp_path, verdict)]) == 1
    captured = capsys.readouterr()
    assert "APPROVAL_PAGE_REFUSED" in captured.err and "APPROVAL_PAGE_SAME" not in captured.out


def test_a_plan_that_cannot_be_read_gives_no_page(tmp_path: Path, monkeypatch, capsys) -> None:
    for key, value in stub_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    (tmp_path / "plan.json").write_text("not json", encoding="utf-8")
    out = tmp_path / "page.md"
    assert approval_page.main(["show", *_made(tmp_path, "PASS"), "--out", str(out)]) == 1
    assert not out.exists() and "page_sha256" not in capsys.readouterr().out
    monkeypatch.setenv("PAGE_SHA256", "0" * 64)
    assert approval_page.main(["check", *_made(tmp_path, "PASS")]) == 1


@pytest.mark.parametrize("verdict", ["ERROR", "", "pass"])
def test_only_the_two_verdicts_are_taken(tmp_path: Path, verdict: str) -> None:
    with pytest.raises(SystemExit):
        approval_page.main(["show", *_made(tmp_path, verdict), "--out", str(tmp_path / "page.md")])


def _verdict(tmp_path: Path, plan: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "plan.json"
    path.write_text(plan, encoding="utf-8")
    command = ["bash", str(ROOT / "scripts/ci/guard_verdict.sh"), str(path)]
    return subprocess.run(command, capture_output=True, text=True, env={**stub_env(tmp_path), "RUNNER_TEMP": str(tmp_path)})


@pytest.mark.parametrize(
    ("changes", "line"),
    [
        ([change("aws_lambda_function.worker", "aws_lambda_function", ["update"])], "verdict=PASS\n"),
        ([change("aws_iam_role.runner", "aws_iam_role", ["delete"])], "verdict=BLOCKED\n"),
    ],
)
def test_the_guard_verdict_is_one_output_line(tmp_path: Path, changes: list[dict[str, Any]], line: str) -> None:
    done = _verdict(tmp_path, json.dumps({"resource_changes": changes}))
    assert (done.returncode, done.stdout) == (0, line)
    assert (tmp_path / "guard.log").exists()


def test_a_guard_error_prints_no_verdict(tmp_path: Path) -> None:
    done = _verdict(tmp_path, "not json")
    assert done.returncode == 1 and done.stdout == "" and "internal error" in done.stderr


@pytest.mark.parametrize(
    ("script", "says"),
    [("approval_page.py", "arguments are required: mode"), ("plan_risk_list.py", "the plan JSON cannot be read")],
)
def test_the_scripts_run_as_files_the_way_the_workflow_runs_them(script: str, says: str) -> None:
    command = ["python3", "-I", f"scripts/ci/{script}"]
    ran = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert ran.returncode != 0 and says in ran.stderr
