"""A persona-verdict run with nothing to judge and nothing new to post ends after its prepare job (rec-7675).

The GitHub fake is adapted from the one in test_verdict_inputs.py (tests never import each other)."""

from __future__ import annotations

import contextlib
import json
import urllib.parse
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.ci_guards.validate_persona_trigger_policy import _unwrap, split_top
from scripts.personas import (
    app_token,
    critique_coupling,
    github_client,
    override,
    plan_critic_carry,
    post_verdict,
    resolve_pr,
    route,
    verdict_inputs,
)
from scripts.personas.terraform_review import builder
from scripts.session import merge_checks
from tests.personas import posting

ROOT = Path(__file__).resolve().parents[2]
REPO, HEAD, BASE = "o/r", "a" * 40, "b" * 40
APP_ID = merge_checks.verdict_app_id((ROOT / route.CONFIG).read_text(encoding="utf-8"))
CODE = next(iter(route.code_personas()))
TRIGGER_PATH = next(path for path, kind in route.UPSTREAM_PATHS.items() if kind == "trigger")
JOBS = yaml.safe_load((ROOT / ".github/workflows/persona-verdict.yml").read_text(encoding="utf-8"))["jobs"]
LATER_JOBS = ("keyprep", "post", "wake")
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
        self.files = [{"filename": "scripts/x.py", "status": "modified"}]
        self.checks: list[dict[str, Any]] = []
        self.posted: list[dict[str, Any]] = []
        self.fail = ""
        self.short = False

    def answer(self, method: str, url: str, token: str | None, body: Any, accept: str) -> tuple[int, bytes]:
        url = urllib.parse.unquote(url)
        if method == "POST":
            self.posted.append(body)
            return 201, json.dumps({"id": len(self.posted), "app": {"id": APP_ID}}).encode()
        if self.fail and self.fail in url:
            return 502, b"{}"
        if "/permission" in url:
            return 200, json.dumps({"role_name": "admin"}).encode()
        if "/compare/" in url:
            return 200, json.dumps({"files": self.files, "merge_base_commit": {"sha": BASE}}).encode()
        if url.endswith("/actions/runs/5"):
            return 200, json.dumps({"run_attempt": 1}).encode()
        if "/artifacts" in url:
            return 200, json.dumps({"artifacts": []}).encode()
        if "/check-runs" in url:
            rows = [r for r in self.checks if "check_name=" not in url or f"check_name={r['name']}&" in url]
            total = len(rows) + 1 if self.short and "check_name=" not in url else len(rows)
            page = rows if "&page=1" in url or "page=" not in url else []
            return 200, json.dumps({"total_count": total, "check_runs": page}).encode()
        if "/contents/" in url:
            return 404, b"{}"
        if "/pulls/7/commits" in url:
            return 200, json.dumps([{"sha": HEAD}]).encode()
        if url.endswith("/pulls/7"):
            return 200, json.dumps(self.pulls[0]).encode()
        assert "/pulls?" in url, url
        return 200, json.dumps([p for p in self.pulls if "state=all" in url or p["state"] == "open"]).encode()


def _check(persona: str, conclusion: str = "success", verdict: str = "PROCEED", ident: int = 1) -> dict[str, Any]:
    return {
        "id": ident,
        "name": merge_checks.persona_check_name(persona),
        "app": {"id": APP_ID},
        "head_sha": HEAD,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": f"2026-12-01T00:00:0{ident}Z",
        "output": {"title": f"verdict {verdict}", "text": ""},
    }


def _gate_row(body: dict[str, Any], **over: Any) -> dict[str, Any]:
    output = {"title": body["output"]["title"], "summary": body["output"]["summary"]}
    row = {"id": 50, "name": body["name"], "app": {"id": APP_ID}, "head_sha": HEAD, "status": "completed"}
    return {**row, "conclusion": body["conclusion"], "started_at": "2026-12-01T00:00:05Z", "output": output, **over}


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
    monkeypatch.setattr(github_client, "FAILED_READS", [])
    monkeypatch.setattr(resolve_pr, "FAILED_READS", github_client.FAILED_READS)
    (tmp_path / "first").mkdir()
    monkeypatch.chdir(tmp_path / "first")
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("OTL_PROJECT_ROOT", str(ROOT))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "event.json"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output.txt"))
    monkeypatch.setenv("GITHUB_RUN_ID", "900")
    for name in ("GITHUB_WORKSPACE", "PERSONA_FALLBACK_RESULT"):
        monkeypatch.delenv(name, raising=False)
    _event()
    return api


def _event(**over: Any) -> None:
    Path("../event.json").write_text(json.dumps({"workflow_run": {**RUN, **over}}))


def _outputs() -> dict[str, str]:
    """The route step's outputs of one resolve and route, in a fresh work folder."""
    target = Path("../output.txt")
    target.write_text("")
    github_client.FAILED_READS.clear()
    assert resolve_pr.main([]) == 0 and route.main([]) == 0
    return dict(line.split("=", 1) for line in target.read_text().splitlines())


def _holds(expr: str, facts: dict[str, str]) -> bool:
    """A job condition of the live workflow: ==, !=, && and ||; an absent fact is empty, as GitHub reads it."""
    expr = _unwrap(expr)
    for op, joined in (("||", any), ("&&", all)):
        terms = split_top(expr, op)
        if len(terms) > 1:
            return joined(_holds(term, facts) for term in terms)
    if expr == "!cancelled()":
        return True
    if " != " in expr:
        name, value = expr.split(" != ")
        return facts.get(name, "") != value.strip("'")
    name, value = expr.split(" == ")
    return facts.get(name, "") == value.strip("'")


def _started(outputs: dict[str, str]) -> list[str]:
    facts = {"needs.prepare.result": "success", **{f"needs.prepare.outputs.{k}": v for k, v in outputs.items()}}
    return [name for name in LATER_JOBS if _holds(JOBS[name]["if"], facts)]


def test_empty_run_skips_keyprep_post_and_wake(github: GitHub) -> None:
    _event(event="push")
    outputs = _outputs()
    assert outputs["routes"] == "0" and outputs["nothing_to_post"] == "true"
    assert _started(outputs) == []
    assert JOBS["prepare"]["outputs"]["nothing_to_post"] == "${{ steps.route.outputs.nothing_to_post }}"


def _post_job(tmp_path: Path, api: GitHub) -> list[dict[str, Any]]:
    """What the post job's own two verbs post, in their own work folder, on the same GitHub answers."""
    work = tmp_path / f"post-{len(list(tmp_path.iterdir()))}"
    work.mkdir()
    api.posted = []
    with contextlib.chdir(work):
        assert posting.run_steps() == 0
    return api.posted


def _push(api: GitHub) -> None:
    _event(event="push")


def _head_already_judged(api: GitHub) -> None:
    api.checks = [_check(CODE)]


def _gate_cannot_conclude_yet(api: GitHub) -> None:
    _event(path=TRIGGER_PATH)


def _trusted_plan_without_a_hand_over(api: GitHub) -> None:
    _event(event="pull_request_target", path=builder.UPSTREAM, run_started_at="2026-12-01T00:00:00Z")


@pytest.mark.parametrize(
    ("setup", "posted_before"),
    [
        (_push, False),
        (_head_already_judged, True),
        (_gate_cannot_conclude_yet, False),
        (_trusted_plan_without_a_hand_over, False),
    ],
    ids=["a-push-to-main", "the-gate-is-posted-already", "no-conclusion-yet", "trusted-plan-hands-nothing-over"],
)
def test_a_run_that_ends_early_would_have_posted_nothing_new(
    github: GitHub, tmp_path: Path, setup: Callable[[GitHub], None], posted_before: bool
) -> None:
    setup(github)
    if posted_before:
        (first,) = _post_job(tmp_path, github)
        github.checks.append(_gate_row(first))
    outputs = _outputs()
    assert outputs["nothing_to_post"] == "true"
    existing = [r for r in github.checks if r["name"] == merge_checks.GATE_CHECK]
    posted = _post_job(tmp_path, github)
    if not existing:
        assert posted == []
        return
    newest = max(existing, key=merge_checks._newest_key)
    assert [(b["name"], b["conclusion"], b["output"]["title"], b["output"]["summary"]) for b in posted] in (
        [],
        [(merge_checks.GATE_CHECK, newest["conclusion"], newest["output"]["title"], newest["output"]["summary"])],
    )


def test_a_refusal_already_posted_ends_early(github: GitHub, tmp_path: Path) -> None:
    github.files = [{"filename": route.CONFIG, "status": "modified"}]
    github.checks = [_check(CODE)]
    (refused,) = [b for b in _post_job(tmp_path, github) if b["name"] == merge_checks.GATE_CHECK]
    assert refused["output"]["title"] == "persona gate refused"
    github.checks.append(_gate_row(refused))
    assert _outputs()["nothing_to_post"] == "true"


def _routes_a_persona(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pass


def _carries_a_verdict(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api.checks = [_check(CODE)]
    patch.setattr(plan_critic_carry, "decide", lambda *a: ([], [{"route": "plan_critic"}], None))


def _has_a_rescout_block(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api.checks = [_check(CODE)]
    patch.setattr(critique_coupling, "decide", lambda *a: ([], [{"route": "plan_critic", "reason": "no_scout"}]))


def _came_from_the_override(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _event(event="workflow_dispatch", path=resolve_pr.OVERRIDE_WORKFLOW, display_title="x")


def _concludes_the_gate_first(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api.checks = [_check(CODE)]


def _no_persona_applies(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch.setattr(route, "route", lambda *a: [])


def _after_a_posted_gate(api: GitHub, tmp_path: Path) -> None:
    api.checks = [_check(CODE)]
    (first,) = _post_job(tmp_path, api)
    api.checks.append(_gate_row(first))


def _changes_the_summary(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _after_a_posted_gate(api, tmp_path)
    api.checks[-1]["output"]["summary"] += " (cut)"


def _changes_the_title(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _after_a_posted_gate(api, tmp_path)
    api.checks[-1]["output"]["title"] = "another"


def _turns_success_into_failure(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _after_a_posted_gate(api, tmp_path)
    api.checks.append(_check(CODE, "failure", "REVISE", ident=2))


def _meets_an_unposted_refusal(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api.files = [{"filename": route.CONFIG, "status": "modified"}]
    api.checks = [_check(CODE)]


def _matches_no_open_pull_request(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    api.pulls = []


def _had_a_failed_read(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _after_a_posted_gate(api, tmp_path)
    api.fail = "filter=all&per_page"


def _had_a_short_read(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _after_a_posted_gate(api, tmp_path)
    api.short = True


def _had_a_failed_read_elsewhere_in_the_step(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _event(event="push")
    work_out = route.work_out

    def failing(*args: Any) -> None:
        work_out(*args)
        resolve_pr.FAILED_READS.append("a read that answered neither 200 nor 404")

    patch.setattr(route, "work_out", failing)


def _has_an_event_that_names_no_kind(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _event(event="")


def _raises(api: GitHub, patch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _after_a_posted_gate(api, tmp_path)

    def refused() -> int:
        raise override.Refused("no verdict App is set")

    patch.setattr(override, "app_id", refused)


@pytest.mark.parametrize(
    "setup",
    [
        _routes_a_persona,
        _carries_a_verdict,
        _has_a_rescout_block,
        _came_from_the_override,
        _concludes_the_gate_first,
        _no_persona_applies,
        _changes_the_summary,
        _changes_the_title,
        _turns_success_into_failure,
        _meets_an_unposted_refusal,
        _matches_no_open_pull_request,
        _has_an_event_that_names_no_kind,
        _had_a_failed_read,
        _had_a_short_read,
        _had_a_failed_read_elsewhere_in_the_step,
        _raises,
    ],
    ids=lambda f: f.__name__.lstrip("_").replace("_", "-"),
)
def test_a_run_with_something_to_say_goes_on(
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    setup: Callable[[GitHub, pytest.MonkeyPatch, Path], None],
) -> None:
    setup(github, monkeypatch, tmp_path)
    outputs = _outputs()
    assert "nothing_to_post" not in outputs
    assert _started(outputs) == list(LATER_JOBS)


def test_a_failed_prepare_leaves_the_later_jobs_as_they_were() -> None:
    facts = {"needs.prepare.result": "failure"}  # no output is written: each condition is as it was before the output existed
    assert [name for name in LATER_JOBS if _holds(JOBS[name]["if"], facts)] == ["post", "wake"]
    assert _started({}) == list(LATER_JOBS)
