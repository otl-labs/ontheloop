"""Evidence read-back of post-merge proof PASS rows (rec-6413, rec-5857): rules, reader seam, contract and SA row."""

from __future__ import annotations

import http.client
import importlib
import json
import re
from datetime import UTC, datetime
from typing import Any

import pytest
import yaml

from scripts import github_repository
from scripts.checks.verification import proof_evidence as pe
from scripts.paths import contract_rel
from scripts.personas import resolve_pr
from scripts.roadmap import approved_text_github as gh
from scripts.roadmap import approved_text_provenance as prov
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import proof_repos as pr

SHA = "a" * 40
OTHER = "b" * 40
MERGE_TIME = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
CONTRACT = fx.REAL_ROOT / "docs/contracts/post-merge-proof.yaml"
SA = fx.REAL_ROOT / "docs/contracts/structural-assumptions.yaml"
RUN_URL = "https://github.com/otl-labs/ontheloop/actions/runs/11"
JOB_URL = "https://github.com/otl-labs/ontheloop/actions/runs/11/job/22"
CHECK_URL = "https://github.com/otl-labs/ontheloop/runs/33"
COMMENT_URL = "https://github.com/otl-labs/ontheloop/pull/44#issuecomment-55"
AUTHOR = "recorded-author"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv(pe.TOKEN_ENV, raising=False)


def _validate():
    return importlib.import_module("scripts.checks.verification.validate_post_merge_proof")


def _shapes() -> pe.Shapes:
    return pe.named_shapes(fx.REAL_ROOT)


def _repo() -> str:
    return github_repository.full_name()


def _run(**over: Any) -> dict[str, Any]:
    body = {
        "id": 11,
        "repository": {"full_name": _repo()},
        "head_sha": SHA,
        "status": "completed",
        "conclusion": "success",
    }
    return body | over


def _job(**over: Any) -> dict[str, Any]:
    return {"id": 22, "run_id": 11, "head_sha": SHA, "status": "completed", "conclusion": "success"} | over


def _check(**over: Any) -> dict[str, Any]:
    return {"id": 33, "head_sha": SHA, "status": "completed", "conclusion": "success"} | over


def _comment(**over: Any) -> dict[str, Any]:
    body = {
        "id": 55,
        "issue_url": f"https://api.github.com/repos/{_repo()}/issues/44",
        "user": {"login": AUTHOR, "id": 7},
        "created_at": "2026-12-21T13:00:00Z",
        "body": f"Verified at {SHA[:7]}: output matched.",
    }
    return body | over


def _getter(bodies: dict[str, Any]):
    def get(path: str) -> Any:
        if path not in bodies:
            raise gh.GitHubError(f"HTTP 404 from {path}")
        return bodies[path]

    return get


def _all(**over: Any):
    repo = _repo()
    bodies = {
        f"repos/{repo}/actions/runs/11": _run(),
        f"repos/{repo}/actions/jobs/22": _job(),
        f"repos/{repo}/check-runs/33": _check(),
        f"repos/{repo}/issues/comments/55": _comment(),
    }
    return _getter(bodies | over)


def _row(url: str, sha: str = SHA) -> dict[str, Any]:
    return {"step": 1, "result": "PASS", "sha": sha, "evidence_url": url, "at": "2026-12-22T10:00:00Z"}


def _recorded(login: str, user_id: int) -> bool:
    return login == AUTHOR


def _refusals(url: str, get, sha: str = SHA, recorded: pe.Recorded = _recorded) -> list[str]:
    return pe.refusals(_row(url, sha), MERGE_TIME, get, _shapes(), slug="demo", recorded=recorded)


def test_a_pass_row_is_refused_unless_its_run_succeeded_at_its_sha():
    repo = _repo()
    assert _refusals(RUN_URL, _all()) == []
    cancelled = _all(**{f"repos/{repo}/actions/runs/11": _run(conclusion="cancelled")})
    assert "conclusion is 'cancelled'" in " ".join(_refusals(RUN_URL, cancelled))
    other_commit = _all(**{f"repos/{repo}/actions/runs/11": _run(head_sha=OTHER)})
    assert "differs from the row sha" in " ".join(_refusals(RUN_URL, other_commit))


def test_each_evidence_kind_is_accepted_on_a_good_body(capsys):
    for url in (RUN_URL, JOB_URL, CHECK_URL, COMMENT_URL):
        assert _refusals(url, _all()) == [], url
    out = capsys.readouterr().out
    assert out.count("accepted auth=anonymous") == 4
    assert "proof evidence: enforce demo step 1 accepted" in out


def test_run_job_and_check_run_refusals():
    repo = _repo()
    other_repo = _all(**{f"repos/{repo}/actions/runs/11": _run(repository={"full_name": "other/repo"})})
    assert "another repository" in " ".join(_refusals(RUN_URL, other_repo))
    in_progress = _all(**{f"repos/{repo}/actions/runs/11": _run(status="in_progress", conclusion=None)})
    assert "not completed" in " ".join(_refusals(RUN_URL, in_progress))
    wrong_run = _all(**{f"repos/{repo}/actions/jobs/22": _job(run_id=99)})
    assert "belongs to run 99" in " ".join(_refusals(JOB_URL, wrong_run))
    failed_job = _all(**{f"repos/{repo}/actions/jobs/22": _job(conclusion="failure")})
    assert "job 22" in " ".join(_refusals(JOB_URL, failed_job))
    bad_check = _all(**{f"repos/{repo}/check-runs/33": _check(head_sha=OTHER)})
    assert "check run 33" in " ".join(_refusals(CHECK_URL, bad_check))
    cancelled_check = _all(**{f"repos/{repo}/check-runs/33": _check(conclusion="cancelled")})
    assert "cancelled" in " ".join(_refusals(CHECK_URL, cancelled_check))


def test_comment_refusals():
    key = f"repos/{_repo()}/issues/comments/55"
    cases = {
        "another PR": _comment(issue_url=f"https://api.github.com/repos/{_repo()}/issues/45"),
        "is not a recorded author": _comment(user={"login": "stranger", "id": 8}),
        "before the implementation merge": _comment(created_at="2026-12-21T11:59:59Z"),
        "does not name the row sha": _comment(body="all good"),
    }
    for needle, body in cases.items():
        text = " ".join(_refusals(COMMENT_URL, _all(**{key: body})))
        assert needle in text or "not the linked PR" in text and needle == "another PR", (needle, text)
    assert _refusals(COMMENT_URL, _all(**{key: _comment(author_association="OWNER")})) == []
    assert _refusals(COMMENT_URL, _all(**{key: _comment(author_association="MEMBER")})) == []


def test_unreadable_links_and_an_expired_deadline_refuse():
    assert "unreadable" in " ".join(_refusals(RUN_URL, _getter({})))
    expired = prov.Deadline(-1)
    reader = pe.default_get(expired)
    text = " ".join(pe.refusals(_row(RUN_URL), MERGE_TIME, reader, _shapes(), slug="demo"))
    assert "deadline exceeded" in text

    def boom(path: str) -> Any:
        raise ValueError("unparsable body")

    assert "unreadable" in " ".join(_refusals(RUN_URL, boom))


def test_an_unmapped_shape_name_refuses():
    shapes = [("mystery", pattern) for _name, pattern in _shapes()]
    text = " ".join(pe.refusals(_row(RUN_URL), MERGE_TIME, _all(), shapes, slug="demo"))
    assert "evidence kind mystery is not read back" in text
    assert pe.refusals(_row("https://example.com/x"), MERGE_TIME, _all(), _shapes()) == []


def test_advisory_mode_fails_nothing_and_push_context_reads_nothing(tmp_path, monkeypatch, capsys):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo, "proof")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    pr.commit(repo, "proof\n\nResolves: rec-1")
    reads: list[str] = []

    def spy(deadline):
        def get(path: str) -> Any:
            reads.append(path)
            raise gh.GitHubError("HTTP 404")

        return get

    monkeypatch.setattr(pe, "default_get", spy)
    failed: list[str] = []
    _validate().validate_post_merge_proof(failed, root=repo, base="main", changed=[pr.PROOF], push_base=None)
    out = capsys.readouterr().out
    assert failed == [] and reads
    assert "WARN" in out and "proof evidence: advisory demo step 1 refused" in out
    reads.clear()
    failed.clear()
    _validate().validate_post_merge_proof(failed, root=repo, base="main", changed=[pr.PROOF], push_base="main")
    assert reads == [] and "proof evidence: skip demo" in capsys.readouterr().out


def test_contract_evidence_readback_covers_every_evidence_shape():
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    assert "evidence_readback" in contract
    for row in contract["evidence_url_shapes"]:
        assert row["name"] in pe.KIND_BY_SHAPE, row["name"]
        assert row["name"] in contract["evidence_readback"], row["name"]
    assert "is_recorded_author" in contract["evidence_readback"]["pr_comment"]
    assert not [r for r in contract["residuals"] if r.get("owner") == "rec-5857"]


def test_structural_assumption_row_names_the_proof_evidence_reader():
    rows = yaml.safe_load(SA.read_text(encoding="utf-8"))["structural_assumptions"]
    ours = [r for r in rows if r.get("location") == "scripts/checks/verification/proof_evidence.py"]
    assert len(ours) == 1
    text = ours[0]["assumption"]
    for needle in (
        "head_sha",
        "user.login",
        "user.id",
        "role_name",
        "created_at",
        "issue_url",
        "repository.full_name",
        "repos/<owner>/<name>/",
    ):
        assert needle in text, needle


def test_reader_helpers_fail_closed_on_bad_inputs(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="unreadable"):
        pe.named_shapes(tmp_path)
    (tmp_path / "docs/contracts").mkdir(parents=True)
    (tmp_path / pr.CONTRACT).write_text("evidence_url_shapes: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        pe.named_shapes(tmp_path)
    assert pe.parse_time("not a time") is None
    assert pe.parse_time("2026-12-21T12:00:00").tzinfo is not None
    no_ids = [("check_run", re.compile("https://x/y"))]
    assert "has no parseable ids" in " ".join(pe.refusals(_row("https://x/y"), MERGE_TIME, _all(), no_ids, slug="demo"))
    seen: list[tuple[str, str | None, float]] = []

    def fake_get(url, tok, timeout):
        seen.append((url, tok, timeout))
        return {"ok": True}

    monkeypatch.setattr(gh, "http_get", fake_get)
    monkeypatch.setenv(pe.TOKEN_ENV, "t0k")
    assert pe.default_get(prov.Deadline(20))("repos/a/b/actions/runs/1") == {"ok": True}
    assert seen[0][0].endswith("/repos/a/b/actions/runs/1") and seen[0][1] == "t0k" and seen[0][2] <= pe.REQUEST_TIMEOUT
    assert pe.auth_label() == "token"


def test_probe_cli_reads_the_proof_file_and_exits_one_on_a_refusal(tmp_path, monkeypatch, capsys):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    pr.commit(repo, "proof")
    bodies = {"value": _run(head_sha=build)}
    monkeypatch.setattr(pe, "default_get", lambda deadline: lambda path: bodies["value"])
    real = _shapes()
    monkeypatch.setattr(pe, "named_shapes", lambda root: real)
    assert pe._probe(pr.SLUG, repo) == 0
    bodies["value"] = _run(head_sha=OTHER)
    assert pe._probe(pr.SLUG, repo) == 1
    assert "differs from the row sha" in capsys.readouterr().out
    pr.write_proof(repo, "c" * 40, [pr.row(1, "PASS", sha=build)])
    assert pe._probe(pr.SLUG, repo) == 1
    assert "does not resolve" in capsys.readouterr().out
    (repo / pr.PROOF).write_text("not: [valid", encoding="utf-8")
    assert pe._probe(pr.SLUG, repo) == 1
    assert pe.merge_committed_at(repo, "c" * 40) is None


def test_main_parses_the_slug_and_returns_the_probe_status(monkeypatch):
    monkeypatch.setattr(pe, "_probe", lambda slug, root: 7 if slug == "x" else 0)
    assert pe.main(["--slug", "x"]) == 7


def _role_reads(monkeypatch, roles: dict[str, str | int]) -> list[str]:
    reads: list[str] = []

    def request(method, url, token, body=None, accept=""):
        login = url.split("/collaborators/")[1].split("/")[0]
        reads.append(login)
        role = roles.get(login, 404)
        if isinstance(role, int):
            return role, b"{}"
        return 200, json.dumps({"role_name": role, "user": {"id": 1}}).encode()

    monkeypatch.setattr(resolve_pr, "request", request)
    return reads


def test_comment_author_follows_the_recorded_author_rule(monkeypatch, capsys):
    key = f"repos/{_repo()}/issues/comments/55"
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda root=None: 7)
    reads = _role_reads(monkeypatch, {"boss": "admin", "lead": "maintain", "bot7": "write", "writer": "write", "x": 500})

    def read(user: Any, association: str = "OWNER") -> str:
        body = _comment(user=user, author_association=association)
        recorded = pe.default_recorded(fx.REAL_ROOT)
        return " ".join(_refusals(COMMENT_URL, _all(**{key: body}), recorded=recorded))

    for user in ({"login": "boss", "id": 1}, {"login": "lead", "id": 2}, {"login": "bot7", "id": 7}):
        assert read(user, association="NONE") == "", user
    for login, user_id in (("writer", 8), ("stranger", 9), ("github-actions[bot]", 41898282)):
        assert f"{login!r} is not a recorded author" in read({"login": login, "id": user_id}), login
    reads.clear()
    for user in (None, {}, {"login": "", "id": 1}):
        assert "no author login" in read(user), user
    for user_id in (None, 0, -1, True, "7"):
        assert "is not a recorded author" in read({"login": "boss", "id": user_id}), user_id
    assert reads == []
    for user in ("boss", {"login": 5, "id": 1}, {"login": "x", "id": 1}):
        assert "unreadable" in read(user), user
    for error in (RuntimeError("no role"), OSError("reset"), http.client.IncompleteRead(b"")):

        def boom(login: str, user_id: int, error: Exception = error) -> bool:
            raise error

        assert "unreadable" in " ".join(_refusals(COMMENT_URL, _all(), recorded=boom))
    capsys.readouterr()


def test_agent_row_is_read_from_origin_main(tmp_path, monkeypatch):
    repo = fx.make_repo(tmp_path)
    rel = contract_rel("project-configuration.yaml")

    def row(agent: int) -> str:
        return yaml.safe_dump({"settings": [{"id": "gates.agent_user.id", "defaults": {"local": agent, "cloud": agent}}]})

    fx.commit_file(repo, rel, row(7))
    fx.push_main(repo)
    fx.write(repo, rel, row(8))
    _role_reads(monkeypatch, {"agent": "write", "boss": "admin"})
    recorded = pe.default_recorded(repo)
    assert recorded("agent", 7) is True
    assert recorded("agent", 8) is False
    fx.git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert recorded("boss", 1) is True
    with pytest.raises(RuntimeError, match="agent account is unreadable"):
        recorded("agent", 7)
