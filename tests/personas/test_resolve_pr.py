"""PR resolution from GitHub-set fields only, the exactly-one rule, and the fail-closed author allowlist (Decision 131)."""

from __future__ import annotations

import email.message
import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import github_client, resolve_pr

SHA = "b" * 40
REPO = "o/r"


def _event(**over: Any) -> dict[str, Any]:
    run = {"head_sha": SHA, "head_repository": {"full_name": REPO}, "head_branch": "feat", "event": "pull_request"}
    run.update(over)
    return {"workflow_run": run}


def _row(number: int = 7, sha: str = SHA, repo: str = REPO, login: str = "dev") -> dict[str, Any]:
    return {
        "number": number,
        "draft": True,
        "head": {"sha": sha, "repo": {"full_name": repo}},
        "base": {"sha": "c" * 40, "ref": "main"},
        "user": {"login": login, "id": 9},
    }


def _fake(rows: list[dict[str, Any]], role: str | int | None = "admin", seen: list[str] | None = None):
    def request(method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        if seen is not None:
            seen.append(url)
        if "/permission" in url:
            if role is None:
                raise OSError("boom")
            if isinstance(role, int):
                return role, b"{}"
            return 200, json.dumps({"role_name": role}).encode()
        return 200, json.dumps(rows).encode()

    return request


def test_resolves_one_pr_and_ignores_pull_requests_array(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()]))
    event = _event(pull_requests=[{"number": 999}])
    out = resolve_pr.resolve(event, REPO, "t")
    assert out["resolved"] and out["number"] == 7 and out["change_id"] == f"{REPO}#7"
    assert out["head_sha"] == SHA and out["base_ref"] == "main" and out["draft"] is True
    assert out["author_login"] == "dev" and out["author_id"] == 9 and out["allowlisted"] is True


def test_non_pull_request_event_has_no_pr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()]))
    assert resolve_pr.resolve(_event(event="push"), REPO, "t")["resolved"] is False


@pytest.mark.parametrize("rows", [[], [_row(), _row(8)]])
def test_exactly_one_rule(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> None:
    monkeypatch.setattr(resolve_pr, "request", _fake(rows))
    assert resolve_pr.resolve(_event(), REPO, "t")["resolved"] is False


def test_stale_head_sha_and_fork_mismatch_do_not_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolve_pr, "request", _fake([_row(sha="d" * 40)]))
    assert resolve_pr.resolve(_event(), REPO, "t")["resolved"] is False
    monkeypatch.setattr(resolve_pr, "request", _fake([_row(repo="fork/r")]))
    assert resolve_pr.resolve(_event(), REPO, "t")["resolved"] is False


def test_query_names_the_head_owner_and_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()], seen=seen))
    resolve_pr.resolve(_event(), REPO, "t")
    assert "head=o:feat" in seen[0]


@pytest.mark.parametrize(
    ("role", "expected"),
    [("admin", True), ("maintain", True), ("write", False), ("read", False), ("none", False), (403, False), (None, False)],
)
def test_allowlist_is_a_live_role_read_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch, role: str | int | None, expected: bool
) -> None:
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda: 12345)
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()], role=role))
    assert resolve_pr.resolve(_event(), REPO, "t")["allowlisted"] is expected


def test_configured_agent_login_author_is_allowlisted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda: 9)
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()], role="write"))
    assert resolve_pr.resolve(_event(), REPO, "t")["allowlisted"] is True


@pytest.mark.parametrize(
    ("role", "configured"),
    [("read", 9), ("none", 9), (403, 9), (None, 9), ("write", 10), ("write", None)],
    ids=["read", "none", "403", "error", "other-id", "no-row"],
)
def test_agent_admission_needs_the_id_and_a_write_role(
    monkeypatch: pytest.MonkeyPatch, role: str | int | None, configured: int | None
) -> None:
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda: configured)
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()], role=role))
    resolved = resolve_pr.resolve(_event(), REPO, "t")
    assert resolved["allowlisted"] is False
    assert resolved["reason"] == "author is not an admin, a maintainer or the configured agent account"


def test_allowlist_reads_the_agent_row_under_the_named_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from scripts.paths import contract_rel

    cfg = tmp_path / contract_rel("project-configuration.yaml")
    cfg.parent.mkdir(parents=True)
    cfg.write_text("settings:\n  - id: gates.agent_user.id\n    defaults: {local: 21, cloud: 21}\n", encoding="utf-8")
    other = tmp_path / "ws" / "main" / cfg.parent.relative_to(tmp_path)
    other.mkdir(parents=True)
    (other / cfg.name).write_text(cfg.read_text().replace("21", "22"), encoding="utf-8")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()], role="write"))
    assert resolve_pr.is_allowlisted(REPO, "a", "t", 21, root=tmp_path) is True
    assert resolve_pr.is_allowlisted(REPO, "a", "t", 22, root=tmp_path) is False
    assert resolve_pr.is_allowlisted(REPO, "a", "t", 22) is True

    def with_user(body: dict) -> object:
        def fake(method: str, url: str, token: str | None, *a: object, **k: object) -> tuple[int, bytes]:
            return 200, json.dumps({"role_name": "write", **body}).encode()

        return fake

    monkeypatch.setattr(resolve_pr, "request", with_user({"user": {"id": 21}}))
    assert resolve_pr.is_allowlisted(REPO, "a", "t", None, root=tmp_path) is True
    monkeypatch.setattr(resolve_pr, "request", with_user({}))
    assert resolve_pr.is_allowlisted(REPO, "a", "t", None, root=tmp_path) is False


def test_unreadable_role_raises_and_an_unknown_account_does_not(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: list[tuple[int, bytes]] = [
        (500, b"{}"),
        (403, b"{}"),
        (200, b"{}"),
        (200, b"no json"),
        (200, b'{"role_name": "write"}'),
    ]
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda: None)
    for answer in answers:
        monkeypatch.setattr(resolve_pr, "request", lambda *a, _answer=answer, **k: _answer)
        with pytest.raises((RuntimeError, ValueError)):
            resolve_pr.is_recorded_author(REPO, "a", "t", 21)
        assert resolve_pr.is_allowlisted(REPO, "a", "t", 21) is False
    monkeypatch.setattr(resolve_pr, "request", lambda *a, **k: (404, b"{}"))
    assert resolve_pr.is_recorded_author(REPO, "a", "t", 21) is False


def test_role_read_keeps_the_login_to_one_path_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()], role="read", seen=seen))
    for login in ("a/permission?x=#", "dependabot[bot]"):
        assert resolve_pr.is_recorded_author(REPO, login, "t") is False
    assert seen == [
        f"/repos/{REPO}/collaborators/a%2Fpermission%3Fx%3D%23/permission",
        f"/repos/{REPO}/collaborators/dependabot[bot]/permission",
    ]


def test_agent_user_id_reads_the_row_and_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from scripts.paths import contract_rel

    cfg = tmp_path / contract_rel("project-configuration.yaml")
    cfg.parent.mkdir(parents=True)
    row = "settings:\n  - id: gates.agent_user.id\n    defaults: {local: %s, cloud: %s}\n"
    for text, expected in (
        (row % (42, 42), 42),
        (row % ("null", "null"), None),
        ("settings:\n  - id: other\n", None),
        (row % (1, 1) + row.split("settings:\n")[1] % (1, 1), None),
        (row % ("'7'", "'7'"), None),
    ):
        cfg.write_text(text, encoding="utf-8")
        assert resolve_pr.agent_user_id(tmp_path) == expected
    cfg.unlink()
    assert resolve_pr.agent_user_id(tmp_path) is None
    workspace = tmp_path / "ws"
    (workspace / "main" / cfg.parent.relative_to(tmp_path)).mkdir(parents=True)
    (workspace / "main" / cfg.relative_to(tmp_path)).write_text(row % (5, 5), encoding="utf-8")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(workspace))
    assert resolve_pr.agent_user_id() == 5


def test_main_writes_resolution_log_line_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(_event()))
    out_file = tmp_path / "out"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    monkeypatch.setattr(resolve_pr, "request", _fake([_row()]))
    assert resolve_pr.main([]) == 0
    assert (
        capsys.readouterr().out.strip() == f"PERSONA-VERDICT head_sha={SHA} change_id={REPO}#7 allowlisted=true override=none"
    )
    assert out_file.read_text() == "allowlisted=true\n"
    assert json.loads((tmp_path / "prepared" / "resolution.json").read_text())["number"] == 7


OVERRIDE_RUN = {
    "id": 70,
    "event": "workflow_dispatch",
    "path": resolve_pr.OVERRIDE_WORKFLOW,
    "head_sha": "d" * 40,
    "head_branch": "main",
    "head_repository": {"full_name": REPO},
}
PROVEN = {
    "run_id": 70,
    "pr": 7,
    "head_sha": SHA,
    "route": "route_a",
    "check_run_id": 55,
    "ids_digest": "f" * 64,
    "approver": "op",
    "approved_at": "t",
    "url": "u",
}


def _override(monkeypatch: pytest.MonkeyPatch, proven: Any, pull: dict[str, Any] | None = None) -> dict[str, Any]:
    from scripts.personas import override

    monkeypatch.setattr(override, "approval", lambda repo, token, run_id: proven)
    row = {"state": "open", "head": {"sha": SHA, "repo": {"full_name": REPO}}, "base": {"sha": "c" * 40, "ref": "main"}}
    row.update(pull or {})
    monkeypatch.setattr(resolve_pr, "get_json", lambda path, token: row)
    return resolve_pr.resolve({"workflow_run": OVERRIDE_RUN}, REPO, "t")


def test_override_path_resolves_an_approved_run_with_no_author_check(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _override(monkeypatch, PROVEN)
    assert got["resolved"] and got["number"] == 7 and got["head_sha"] == SHA and not got["allowlisted"]
    assert got["override"]["run_id"] == 70 and got["override"]["approver"] == "op"


@pytest.mark.parametrize(
    "pull",
    [
        {"state": "closed"},
        {"head": {"sha": "9" * 40, "repo": {"full_name": REPO}}},
        {"head": {"sha": SHA, "repo": {"full_name": "x/y"}}},
    ],
)
def test_override_path_closed_moved_or_foreign_is_unresolved(monkeypatch: pytest.MonkeyPatch, pull: dict[str, Any]) -> None:
    assert not _override(monkeypatch, PROVEN, pull)["resolved"]


def test_override_path_unproven_run_is_unresolved(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not _override(monkeypatch, None)["resolved"]
    from scripts.personas import override

    def boom(*a: Any) -> Any:
        raise override.Refused("api")

    monkeypatch.setattr(override, "approval", boom)
    assert not resolve_pr.resolve({"workflow_run": OVERRIDE_RUN}, REPO, "t")["resolved"]


def test_a_dispatch_run_of_another_path_keeps_the_no_routes_rule() -> None:
    other = {**OVERRIDE_RUN, "path": ".github/workflows/other.yml"}
    assert not resolve_pr.resolve({"workflow_run": other}, REPO, "t")["resolved"]


def test_resolution_carries_the_pr_body(monkeypatch: pytest.MonkeyPatch) -> None:
    row = {**_row(), "body": "BLOCKING: x"}
    monkeypatch.setattr(resolve_pr, "request", _fake([row]))
    out = resolve_pr.resolve(_event(), REPO, "t")
    assert out["body"] == "BLOCKING: x" and out["body_oversized"] is False
    big = {**_row(), "body": "x" * (resolve_pr.BODY_CAP + 1)}
    monkeypatch.setattr(resolve_pr, "request", _fake([big]))
    out = resolve_pr.resolve(_event(), REPO, "t")
    assert out["body"] == "" and out["body_oversized"] is True


class _Reply(io.BytesIO):
    status = 200


@pytest.mark.parametrize(
    ("method", "answers", "status", "asked"),
    [
        ("GET", [502, OSError("reset"), 200], 200, 3),
        ("GET", [502, 502, 502, 200], 502, 3),
        ("GET", [404, 200], 404, 1),
        ("POST", [502, 200], 502, 1),
    ],
    ids=["a-read-is-tried-again", "three-tries", "an-answer-is-final", "a-write-is-sent-once"],
)
def test_a_read_that_github_drops_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, method: str, answers: list[Any], status: int, asked: int
) -> None:
    seen: list[int] = []

    def urlopen(req: Any, timeout: int) -> _Reply:
        answer = answers[len(seen)]
        seen.append(1)
        if isinstance(answer, Exception):
            raise answer
        if answer != 200:
            raise urllib.error.HTTPError(req.full_url, answer, "", email.message.Message(), io.BytesIO(b"{}"))
        return _Reply(b"{}")

    monkeypatch.setattr(github_client.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(github_client.time, "sleep", lambda seconds: None)
    assert github_client.request(method, "/x", "t") == (status, b"{}") and len(seen) == asked


@pytest.mark.parametrize(("seconds", "asked"), [(1.0, 3), (60.0, 1)], ids=["fast", "a-slow-read-is-not-tried-again"])
def test_a_read_that_never_connects_raises(monkeypatch: pytest.MonkeyPatch, seconds: float, asked: int) -> None:
    clock = [0.0]
    seen: list[int] = []

    def urlopen(req: Any, timeout: int) -> _Reply:
        seen.append(1)
        clock[0] += seconds
        raise OSError("down")

    monkeypatch.setattr(github_client.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(github_client.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(github_client.time, "monotonic", lambda: clock[0])
    with pytest.raises(OSError, match="down"):
        github_client.request("GET", "/x", "t")
    assert len(seen) == asked
