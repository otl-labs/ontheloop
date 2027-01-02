"""The posting job works its inputs out itself, with the code that started the run; a result only fills its own check."""

from __future__ import annotations

import contextlib
import hashlib
import json
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import (
    app_token,
    critique_coupling,
    github_client,
    override,
    post_verdict,
    resolve_pr,
    route,
    verdict_inputs,
)
from scripts.personas.terraform_review import builder, handover
from scripts.session import merge_checks
from src.persona_hosts import image_pin
from tests.personas import posting

ROOT = Path(__file__).resolve().parents[2]
REPO, HEAD, BASE, MOVED = "o/r", "a" * 40, "b" * 40, "c" * 40
APP_ID = merge_checks.verdict_app_id((ROOT / route.CONFIG).read_text(encoding="utf-8"))
CODE = next(iter(route.code_personas()))
FIXTURE = "canary_persona"
RUN = {
    "id": 5,
    "event": "pull_request",
    "path": route.CI_PATH,
    "conclusion": "success",
    "run_attempt": 1,
    "head_sha": HEAD,
    "head_branch": "feat",
    "head_repository": {"full_name": REPO},
}
PULL = {
    "number": 7,
    "state": "open",
    "head": {"sha": HEAD, "repo": {"full_name": REPO}},
    "base": {"ref": "main", "sha": BASE},
    "user": {"login": "dev", "id": 3},
}


class GitHub:
    """GitHub's answers for one pull request, editable by each test; every created check run is kept."""

    def __init__(self) -> None:
        self.pulls: list[dict[str, Any]] = [PULL]
        self.role = "admin"
        self.files = [{"filename": "scripts/x.py", "status": "modified"}]
        self.checks: list[dict[str, Any]] = []
        self.posted: list[dict[str, Any]] = []
        self.fail = ""
        self.attempt = 1
        self.asked: list[str] = []

    def answer(self, method: str, url: str, token: str | None, body: Any, accept: str) -> tuple[int, bytes]:
        url = urllib.parse.unquote(url)
        self.asked.append(url)
        if method == "POST":
            self.posted.append(body)
            return 201, json.dumps({"id": len(self.posted), "app": {"id": APP_ID}}).encode()
        if self.fail and self.fail in url:
            return 502, b"{}"
        if "/permission" in url:
            return 200, json.dumps({"role_name": self.role}).encode()
        if "/compare/" in url:
            return 200, json.dumps({"files": self.files, "merge_base_commit": {"sha": BASE}}).encode()
        if url.endswith("/actions/runs/5"):
            return 200, json.dumps({"run_attempt": self.attempt}).encode()
        if "/check-runs" in url:
            rows = [r for r in self.checks if "check_name=" not in url or f"check_name={r['name']}&" in url]
            return 200, json.dumps({"total_count": len(rows), "check_runs": rows}).encode()
        if "/contents/" in url:
            return 404, b"{}"
        if "/pulls/7/commits" in url:
            return 200, json.dumps([{"sha": HEAD}]).encode()
        if url.endswith("/pulls/7"):
            return 200, json.dumps(self.pulls[0]).encode()
        assert "/pulls?" in url, url
        return 200, json.dumps([p for p in self.pulls if "state=all" in url or p["state"] == "open"]).encode()


def _check(persona: str, verdict: str = "PROCEED") -> dict[str, Any]:
    return {
        "id": 1,
        "name": merge_checks.persona_check_name(persona),
        "app": {"id": APP_ID},
        "head_sha": HEAD,
        "status": "completed",
        "conclusion": "success",
        "started_at": "2026-12-01T00:00:00Z",
        "output": {"title": f"verdict {verdict}", "text": ""},
    }


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHub:
    @contextlib.contextmanager
    def session(repo: str, app: int) -> Iterator[str]:
        yield "app-token"

    api = GitHub()
    monkeypatch.setattr(github_client, "_answer", api.answer)
    monkeypatch.setattr(app_token, "session", session)
    monkeypatch.setattr(override, "lookup", lambda *a: None)
    monkeypatch.setattr(post_verdict.execute, "schema_for", lambda *a: {"type": "object"})
    monkeypatch.setattr(verdict_inputs.time, "sleep", lambda seconds: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTL_PROJECT_ROOT", str(ROOT))  # run.py main() pins it before it calls the verb
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "event.json"))
    monkeypatch.setenv("GITHUB_RUN_ID", "900")
    for name in ("GITHUB_WORKSPACE", "GITHUB_OUTPUT", "PERSONA_FALLBACK_RESULT"):
        monkeypatch.delenv(name, raising=False)
    _event()
    return api


def _run_job() -> int:
    return posting.run_steps()


def _event(**over: Any) -> None:
    Path("event.json").write_text(json.dumps({"workflow_run": {**RUN, **over}}))


def _result(persona: str, verdict: str = "PROCEED", folder: str = "results", **over: Any) -> None:
    Path(folder).mkdir(exist_ok=True)
    out = json.dumps({"outcome": "success", "verdict": verdict, "findings": []})
    doc = {"route": persona, "exit_code": 0, "timed_out": False, "stdout": out, **over}
    Path(folder, f"{persona}.json").write_text(json.dumps(doc))


def _titles(api: GitHub) -> dict[str, str]:
    assert {b["head_sha"] for b in api.posted} <= {HEAD}
    return {b["name"]: b["output"]["title"] for b in api.posted if b["name"] != merge_checks.GATE_CHECK}


def test_the_posting_job_reads_its_inputs_from_github(github: GitHub) -> None:
    _result(CODE, pr=8, head_sha=MOVED, name="persona-verdict/other", allowlisted=False)
    assert _run_job() == 0
    assert _titles(github) == {merge_checks.persona_check_name(CODE): "verdict PROCEED"}
    assert json.loads(route.ROUTES.read_text())["routes"] == [CODE]


def test_the_checks_match_the_ones_the_first_jobs_files_give(github: GitHub, tmp_path: Path) -> None:
    for number, setup in enumerate((lambda: _result(CODE, "REVISE"), lambda: None)):
        work = tmp_path / str(number)
        work.mkdir()
        with contextlib.chdir(work):
            setup()
            assert resolve_pr.main([]) == 0 and route.main([]) == 0
            posting.post_all(ROOT, Path.cwd(), REPO, "t")
            first, github.posted = github.posted, []
            for path in Path("prepared").iterdir():
                path.unlink()
            Path("prepared").rmdir()
            assert _run_job() == 0
            assert first and github.posted == first
            github.posted = []


def test_files_already_in_the_folder_stop_the_job(github: GitHub) -> None:
    _result(CODE)
    Path("prepared").mkdir()
    assert _run_job() == 1 and github.posted == []


def test_a_persona_that_applies_without_a_result_gets_the_no_result_check(github: GitHub) -> None:
    assert _run_job() == 0
    assert _titles(github) == {merge_checks.persona_check_name(CODE): "no result"}


def test_a_result_for_a_persona_that_does_not_apply_is_ignored(github: GitHub) -> None:
    _result("plan_critic")
    _result(CODE)
    assert _run_job() == 0
    assert set(_titles(github)) == {merge_checks.persona_check_name(CODE)}


@pytest.mark.parametrize("came_back", [True, False], ids=["a-result", "no-result"])
def test_a_head_that_has_the_verdict_gets_only_a_new_result(github: GitHub, came_back: bool) -> None:
    github.checks = [_check(CODE)]
    if came_back:
        _result(CODE, "REVISE")
    assert _run_job() == 0
    assert _titles(github) == ({merge_checks.persona_check_name(CODE): "verdict REVISE"} if came_back else {})
    (gate,) = [b for b in github.posted if b["name"] == merge_checks.GATE_CHECK]
    assert gate["conclusion"] == ("failure" if came_back else "success")


def test_a_new_result_wins_over_a_verdict_that_could_be_carried() -> None:
    entries = [{"route": "a"}, {"route": "b"}]
    assert route._judged_by_result(["a", "b", "c"], ["c"], entries, frozenset({"a"})) == (["a", "c"], [{"route": "b"}])
    assert route._judged_by_result(["a", "b", "c"], ["c"], entries, frozenset()) == (["c"], entries)


@pytest.mark.parametrize(
    ("scout_said", "critic_check", "title"),
    [
        ("NO_FLAGS", {"title": "verdict PROCEED"}, "verdict PROCEED"),
        ("NO_FLAGS", {"title": "no result"}, "verdict PROCEED"),
        ("BLOCK", {"title": "no result"}, "re-scout required"),
    ],
    ids=["posted-before", "had-no-result", "scout-blocks"],
)
def test_a_re_run_posts_the_critic_and_leaves_a_carried_scout_alone(
    github: GitHub, monkeypatch: pytest.MonkeyPatch, scout_said: str, critic_check: dict[str, Any], title: str
) -> None:
    scout, critic = critique_coupling.SCOUT, critique_coupling.CRITIC
    monkeypatch.setattr(critique_coupling, "_lane", lambda root: critique_coupling.ACTIONS)
    monkeypatch.setattr(route, "route", lambda *a: [scout, critic])
    github.files = [{"filename": "docs/plans/PLAN-x.yaml", "status": "modified"}]
    github.checks = [_check(scout, scout_said), {**_check(critic), "output": critic_check}]
    _event(path=next(path for path, kind in route.UPSTREAM_PATHS.items() if kind == "trigger"))
    _result(critic)
    assert _run_job() == 0
    assert _titles(github) == {merge_checks.persona_check_name(critic): title}
    (gate,) = [b for b in github.posted if b["name"] == merge_checks.GATE_CHECK]
    assert gate["conclusion"] == ("success" if title == "verdict PROCEED" else "failure")


def test_a_verdict_with_a_later_check_over_it_still_counts_when_posting(github: GitHub) -> None:
    github.checks = [{**_check(CODE), "output": {"title": "overridden"}}, _check(CODE, "REVISE")]
    assert _run_job() == 0 and _titles(github) == {}
    assert any("filter=all" in url and "check_name=" in url for url in github.asked)


CLOSED = {**PULL, "state": "closed"}
MERGED = {**CLOSED, "merged_at": "2026-12-01T00:00:00Z"}
MOVED_ON = {**PULL, "head": {**PULL["head"], "sha": MOVED}}  # type: ignore[dict-item]


@pytest.mark.parametrize(
    "pulls", [[CLOSED], [CLOSED, {**PULL, "number": 8}]], ids=["closed-or-merged", "opened-again-as-another"]
)
def test_a_pull_request_that_closed_on_the_same_head_gets_its_checks(github: GitHub, pulls: list[dict[str, Any]]) -> None:
    github.pulls = pulls
    _result(CODE)
    assert _run_job() == 0
    assert _titles(github) == {merge_checks.persona_check_name(CODE): "verdict PROCEED"}
    assert json.loads(Path("prepared/resolution.json").read_text())["number"] == pulls[-1]["number"]


@pytest.mark.parametrize("pull", [CLOSED, MERGED], ids=["closed", "merged"])
def test_a_closed_pull_request_without_a_result_gets_nothing(github: GitHub, pull: dict[str, Any]) -> None:
    github.pulls = [pull]
    assert _run_job() == 0 and github.posted == []


@pytest.mark.parametrize("pulls", [[], [MOVED_ON], [CLOSED, CLOSED]], ids=["none", "a-newer-commit", "two-closed"])
def test_a_head_no_one_pull_request_is_on_gets_nothing(github: GitHub, pulls: list[dict[str, Any]]) -> None:
    github.pulls = pulls
    _result(CODE)
    assert _run_job() == 0 and github.posted == []


def test_the_author_is_checked_again(github: GitHub) -> None:
    github.role = "read"
    _result(CODE)
    assert _run_job() == 0
    assert _titles(github) == {merge_checks.persona_check_name(CODE): "author not on allowlist"}


@pytest.mark.parametrize("part", ["/pulls?", "/compare/", "/permission"])
def test_a_failed_read_posts_nothing_and_fails_the_job(github: GitHub, part: str) -> None:
    github.fail = part
    _result(CODE)
    assert _run_job() == 1 and github.posted == []


def test_a_failed_read_of_the_heads_checks_posts_nothing_and_fails_the_job(github: GitHub) -> None:
    github.checks, github.fail = [_check(CODE)], "check_name="
    assert _run_job() == 1 and github.posted == []


DIGEST = "Plan summary: 1 to change\n"
BINDING = {"pr": 7, "head_sha": HEAD, "plan_sha256": "c" * 64, "digest_sha256": "d" * 64}


@pytest.fixture
def trusted(github: GitHub, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"answers": [{"binding": BINDING}], "asked": 0}

    def prepare(resolution: dict[str, Any], run: dict[str, Any], repo: str, token: str | None) -> dict[str, Any]:
        answer = state["answers"][min(state["asked"], len(state["answers"]) - 1)]
        state["asked"] += 1
        if answer:
            files = [{"path": "terraform/personal/q.tf", "before": "a = 1\n", "after": "a = 2\n"}]
            builder.PREPARED.write_text(json.dumps({"digest": DIGEST, "files": files}))
        return {"routes": [builder.PERSONA], "plan_paths": [], "trusted_plan": True, **answer}

    monkeypatch.setattr(handover, "prepare", prepare)
    _event(event="pull_request_target", path=builder.UPSTREAM)
    return state


def _line(api: GitHub) -> dict[str, Any]:
    lines = api.posted[0]["output"]["text"].split("\n")
    (line,) = [ln for ln in lines if ln.startswith(verdict_inputs.BINDING_PREFIX)]
    found: dict[str, Any] = json.loads(line.removeprefix(verdict_inputs.BINDING_PREFIX).removesuffix(" -->"))
    return found


def test_a_trusted_plan_verdict_names_the_input_and_image_the_job_read(github: GitHub, trusted: dict[str, Any]) -> None:
    _result(builder.PERSONA, folder="results-fallback", image_digest="sha256:" + "e" * 64)
    assert _run_job() == 0
    record = _line(github)
    assert github.posted[0]["name"] == f"persona-verdict/{builder.PERSONA}" and trusted["asked"] == 1
    assert {k: record[k] for k in BINDING} == BINDING
    assert record["input_sha256"]["terraform_digest"] == hashlib.sha256(DIGEST.encode()).hexdigest()
    assert record["image_digest"] == image_pin.load_pin(ROOT).digest


@pytest.mark.parametrize(
    ("answers", "verdict", "title"),
    [
        ([{}, {"binding": BINDING}], "PROCEED", "verdict PROCEED"),
        ([{}], "PROCEED", "no result"),
        ([{}], "REVISE", "no result"),
    ],
)
def test_a_hand_over_that_cannot_be_read_again_is_retried_then_no_result(
    github: GitHub, trusted: dict[str, Any], answers: list[Any], verdict: str, title: str
) -> None:
    trusted["answers"] = answers
    _result(builder.PERSONA, verdict, folder="results-fallback")
    assert _run_job() == 0
    assert _titles(github) == {f"persona-verdict/{builder.PERSONA}": title}


def test_a_plan_run_that_was_run_again_gets_nothing_from_this_run(github: GitHub, trusted: dict[str, Any]) -> None:
    github.attempt = 2
    _result(builder.PERSONA, folder="results-fallback")
    assert _run_job() == 1 and github.posted == []


def test_a_failed_review_keeps_its_own_reason_when_the_hand_over_is_refused(github: GitHub, trusted: dict[str, Any]) -> None:
    trusted["answers"] = [{}]
    _result(builder.PERSONA, folder="results-fallback", failure="input_incomplete")
    assert _run_job() == 0
    assert _titles(github) == {f"persona-verdict/{builder.PERSONA}": "failed: input_incomplete"}


@pytest.mark.parametrize(
    ("proven", "pull", "counts"),
    [(True, PULL, True), (True, MERGED, True), (True, MOVED_ON, False), (False, PULL, False)],
    ids=["approved", "approved-then-merged", "a-newer-commit", "not-proven"],
)
def test_an_override_is_proved_when_the_job_reads_its_inputs(
    github: GitHub, monkeypatch: pytest.MonkeyPatch, proven: bool, pull: dict[str, Any], counts: bool
) -> None:
    github.pulls = [pull]
    approval = {"run_id": 5, "pr": 7, "head_sha": HEAD, "route": CODE, "check_run_id": 3, "ids_digest": "d"}
    approval |= {"approver": "op", "approved_at": "2026-12-01T00:00:00Z", "url": "https://example.test/5"}
    title = f"persona-verdict-override 7 {HEAD} {CODE} 3 d"
    asked: list[Any] = []
    monkeypatch.setattr(override, "approval", lambda *a: approval if proven else None)

    def plan_override(resolution: dict[str, Any], *rest: Any) -> dict[str, Any]:
        asked.append(resolution["override"])
        return _override_body()

    monkeypatch.setattr(post_verdict, "plan_override", plan_override)
    _event(
        event="workflow_dispatch", path=resolve_pr.OVERRIDE_WORKFLOW, head_sha=BASE, head_branch="main", display_title=title
    )
    assert _run_job() == 0
    assert _titles(github) == ({merge_checks.persona_check_name(CODE): "overridden"} if counts else {})
    assert len(asked) == int(counts)


def _override_body() -> dict[str, Any]:
    return {
        "name": merge_checks.persona_check_name(CODE),
        "head_sha": HEAD,
        "conclusion": "success",
        "title": "overridden",
        "summary": "s",
        "text": None,
    }
