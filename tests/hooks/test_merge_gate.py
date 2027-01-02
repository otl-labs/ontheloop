"""The merge gate adapter, run through the shim as the harness does (payload on stdin)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.fixtures import merge_overlap_repos as fx
from tests.fixtures.project_root import make_fixture_project

sys.path.insert(0, str(fx.REAL_ROOT / ".claude" / "hooks"))
import merge_gate as mg  # noqa: E402

from scripts.session import merge_overlap, merge_pr, merge_scout_inputs  # noqa: E402


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    tmp = tmp_path_factory.mktemp("gate")
    f = fx.Fixture(tmp)
    f.branch_pr(1, "a.txt", "pr\n", name="pr1")  # overlaps once main edits a.txt
    f.branch_pr(2, "b.txt", "pr\n", name="pr2")  # disjoint
    f.branch_pr(3, "c.txt", "pr\n", name="pr3", message="pr 3\n\nClaude-Session: https://claude.ai/code/session_BUILD\n")
    f.advance_main("a.txt", "main\n")
    project = tmp / "project"
    project.mkdir()
    fx.install_project(project)
    # the project dir is itself the gated checkout
    fx.git(project, "init", "-b", "main")
    fx.git(project, "remote", "add", "origin", f.origin_url)
    f.set_github_identity(project)
    other = tmp / "other"
    other.mkdir()
    fx.git(other, "init", "-b", "main")
    outside = tmp / "outside"
    outside.mkdir()
    return {"project": project, "other": other, "outside": outside, "origin": f.origin, "tmp": tmp}


def _run(env: dict[str, Path], payload: str, cwd: str = "other", **kw):  # noqa: ANN003, ANN202
    return fx.run_shim(env["project"], payload, cwd=env[cwd], **kw)


def _head(env: dict[str, Path], number: int) -> str:
    return fx.git(env["origin"], "rev-parse", f"refs/pull/{number}/head")


def _no_private_ref(env: dict[str, Path]) -> None:
    refs = fx.git(env["project"], "for-each-ref", "refs/merge-overlap")
    assert refs == ""


@pytest.mark.parametrize("cwd", ["other", "outside"])
def test_gates_the_fixture_checkout_whatever_the_cwd(env: dict[str, Path], cwd: str) -> None:
    r = _run(env, fx.merge_payload(1), cwd)
    assert r.returncode == 2 and "OVERLAP" in r.stderr


def test_overlap_denies_naming_files_and_remedy(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(1))
    assert r.returncode == 2
    assert "a.txt" in r.stderr and "update_pull_request_branch" in r.stderr
    assert "unavailable" not in r.stderr.lower()
    _no_private_ref(env)


def test_clear_allows_silently(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(2, expectedHeadSha=_head(env, 2)))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    _no_private_ref(env)


def test_float_pull_number_accepted(env: dict[str, Path]) -> None:
    payload = fx.merge_payload(2.0, expectedHeadSha=_head(env, 2))
    assert _run(env, payload).returncode == 0


def test_auto_merge_and_full_server_gated_the_same(env: dict[str, Path]) -> None:
    for tool in ("mcp__github__enable_pr_auto_merge", "mcp__github-full__merge_pull_request"):
        r = _run(env, fx.merge_payload(1, tool=tool))
        assert r.returncode == 2 and "OVERLAP" in r.stderr


def test_fetch_failure_denies(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(999))
    assert r.returncode == 2 and "fetch failed" in r.stderr


def test_malformed_json_denies(env: dict[str, Path]) -> None:
    r = _run(env, '{"tool_name": "mcp__github__merge_pull_request", ')
    assert r.returncode == 2 and "malformed" in r.stderr


@pytest.mark.parametrize("number", [None, True, "1", 0, -3])
def test_bad_pull_number_denies(env: dict[str, Path], number: object) -> None:
    r = _run(env, fx.merge_payload(number))
    assert r.returncode == 2 and "pullNumber" in r.stderr


def test_malformed_expected_sha_denies(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(2, expectedHeadSha="zzzz"))
    assert r.returncode == 2 and "zzzz" in r.stderr


def test_mismatched_expected_sha_names_both(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(2, expectedHeadSha="deadbeef"))
    assert r.returncode == 2 and "deadbeef" in r.stderr and "differs" in r.stderr


def test_short_and_upper_expected_sha_resolve(env: dict[str, Path]) -> None:
    head = fx.git(env["origin"], "rev-parse", "refs/pull/2/head")
    assert _run(env, fx.merge_payload(2, expectedHeadSha=head[:8].upper())).returncode == 0
    assert _run(env, fx.merge_payload(2, expectedHeadSha=head)).returncode == 0


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/OTL-Labs/OnTheLoop",
        "git@github.com:otl-labs/ontheloop.git",
        "http://proxyuser@127.0.0.1:41234/git/otl-labs/ontheloop",
    ],
)
def test_origin_forms_reach_the_predicate(env: dict[str, Path], url: str) -> None:
    project = env["project"]
    old = fx.git(project, "config", "--get", "remote.origin.url")
    fx.git(project, "config", "remote.origin.url", url)
    fx.git(project, "config", "--add", f"url.file://{env['origin']}.insteadOf", url)
    try:
        r = _run(env, fx.merge_payload(1))
    finally:
        fx.git(project, "config", "remote.origin.url", old)
        fx.git(project, "config", "--fixed-value", "--unset", f"url.file://{env['origin']}.insteadOf", url)
    assert r.returncode == 2 and "OVERLAP" in r.stderr


def test_insteadof_mapped_origin_reads_identity_from_config(env: dict[str, Path]) -> None:
    assert fx.git(env["project"], "config", "--get", "remote.origin.url") == fx.GITHUB_URL
    assert "OVERLAP" in _run(env, fx.merge_payload(1)).stderr


def test_missing_origin_denies_unavailable(env: dict[str, Path]) -> None:
    project = env["project"]
    old = fx.git(project, "config", "--get", "remote.origin.url")
    fx.git(project, "remote", "remove", "origin")
    try:
        r = _run(env, fx.merge_payload(1))
    finally:
        fx.git(project, "remote", "add", "origin", env["origin"].as_uri())
        fx.git(project, "config", "remote.origin.url", old)
    assert r.returncode == 2 and "UNAVAILABLE" in r.stderr


def test_other_repository_and_other_tool_allowed(env: dict[str, Path]) -> None:
    import json

    other_repo = json.dumps(
        {"tool_name": "mcp__github__merge_pull_request", "tool_input": {"owner": "x", "repo": "y", "pullNumber": 1}}
    )
    assert _run(env, other_repo).returncode == 0
    assert _run(env, fx.merge_payload(1, tool="mcp__github__merge_pull_request_note")).returncode == 0
    assert _run(env, fx.merge_payload(1, tool="mcp__github__get_file_contents")).returncode == 0


def test_fetch_leaves_fetch_head_untouched_and_uses_private_ref(env: dict[str, Path]) -> None:
    fh = env["project"] / ".git" / "FETCH_HEAD"
    before = fh.read_bytes() if fh.exists() else None
    assert _run(env, fx.merge_payload(1)).returncode == 2
    assert (fh.read_bytes() if fh.exists() else None) == before
    _no_private_ref(env)


def test_shallow_clone_resolves_only_after_deepen(tmp_path: Path) -> None:
    f = fx.Fixture(tmp_path)
    f.branch_pr(1, "a.txt", "pr\n")
    for i in range(4):
        f.advance_main("a.txt" if i == 3 else f"m{i}.txt", f"{i}\n")
    project = f.clone("shallow", depth=1)
    assert fx.git(project, "rev-parse", "--is-shallow-repository") == "true"
    fx.install_project(project)
    r = fx.run_shim(project, fx.merge_payload(1), cwd=tmp_path)
    assert r.returncode == 2 and "OVERLAP" in r.stderr and "a.txt" in r.stderr


_BUILD = "pr 3\n\nClaude-Session: https://claude.ai/code/session_BUILD\n"


def test_foreign_trailer_in_commit_message_denies(env: dict[str, Path]) -> None:
    msg = "pr 3\n\nClaude-Session: https://claude.ai/code/session_COORD\n"
    r = _run(env, fx.merge_payload(3, commit_message=msg))
    assert r.returncode == 2 and "attribution" in r.stderr
    assert "Claude-Session: https://claude.ai/code/session_BUILD" in r.stderr
    _no_private_ref(env)


def test_branch_trailer_in_commit_message_allows(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(3, commit_message=_BUILD, expectedHeadSha=_head(env, 3)))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_dropped_branch_trailer_denies(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(3, commit_message="pr 3\n"))
    assert r.returncode == 2 and "missing ['BUILD']" in r.stderr


def test_no_commit_message_or_no_trailer_unchanged(env: dict[str, Path]) -> None:
    named_3 = fx.merge_payload(3, expectedHeadSha=_head(env, 3))
    named_2 = fx.merge_payload(2, commit_message="pr 2\n", expectedHeadSha=_head(env, 2))
    assert _run(env, named_3).returncode == 0
    assert _run(env, named_2).returncode == 0


def test_non_string_commit_message_denies(env: dict[str, Path]) -> None:
    r = _run(env, fx.merge_payload(3, commit_message=["x"]))
    assert r.returncode == 2 and "commit_message" in r.stderr and "malformed" in r.stderr


_HEAD = "a" * 40


def _stub_judge(monkeypatch: pytest.MonkeyPatch, overlap_kind: str, scout: merge_scout_inputs.Verdict) -> list[list[str]]:
    monkeypatch.setattr(mg, "_fetch", lambda *a, **k: subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(mg, "_git", lambda *a, **k: subprocess.CompletedProcess([], 0, _HEAD + "\n", ""))
    verdict = merge_overlap.Verdict(overlap_kind, "b" * 40, 2, ("a.txt",) if overlap_kind == "OVERLAP" else ())
    monkeypatch.setattr(merge_overlap, "overlap", lambda *a, **k: verdict)
    calls: list[list[str]] = []

    def check(argv: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
        assert argv[3:5] == ["-m", "scripts.session.merge_scout_inputs"]
        calls.append(argv)
        line = merge_scout_inputs.format_line(scout)
        return subprocess.CompletedProcess(argv, merge_scout_inputs._EXIT[scout.kind], line + "\n", "")

    monkeypatch.setattr(mg, "_exec", check)
    monkeypatch.setattr(mg, "_persona_leg_app", lambda *a: ([], None, None))
    monkeypatch.setattr(mg, "_checks_denial", lambda *a, **k: 0)
    return calls


def _call() -> mg._Call:
    return mg._Call("otl-labs", "ontheloop", 7, _HEAD, None, True)


def test_judge_refuses_a_stale_plan_after_a_clear_overlap(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stale = merge_scout_inputs.Verdict(
        merge_scout_inputs.STALE, ("PLAN-x.yaml",), "PLAN-x.yaml: scout inputs moved on main (decisions)"
    )
    calls = _stub_judge(monkeypatch, "CLEAR", stale)
    assert mg._judge(Path("."), _call(), mg._Deadline()) == 2
    err = capsys.readouterr().err
    assert "PLAN-x.yaml" in err and "decisions" in err and "re-scout required" in err and "--ff-only" in err
    assert len(calls) == 1 and calls[0][calls[0].index("--base-ref") + 1] == "refs/remotes/origin/main"


def test_judge_denies_when_scout_inputs_are_unavailable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stub_judge(
        monkeypatch, "CLEAR", merge_scout_inputs.Verdict(merge_scout_inputs.UNAVAILABLE, reason="git merge-tree exited 2")
    )
    assert mg._judge(Path("."), _call(), mg._Deadline()) == 2
    assert "scout-inputs: UNAVAILABLE: git merge-tree exited 2" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("code", "said"),
    [(0, ""), (0, "MERGE-SCOUT-INPUTS STALE path=x candidates=1"), (1, "Traceback"), (0, "noise\nMERGE-SCOUT-INPUTS CLEAR x")],
)
def test_judge_denies_when_the_plan_check_gives_no_matching_verdict(
    code: int, said: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stub_judge(monkeypatch, "CLEAR", merge_scout_inputs.Verdict(merge_scout_inputs.CLEAR))
    monkeypatch.setattr(mg, "_exec", lambda *a: subprocess.CompletedProcess([], code, said, ""))
    assert mg._judge(Path("."), _call(), mg._Deadline()) == 2
    assert f"scout-inputs: UNAVAILABLE: the check exited {code} without a verdict" in capsys.readouterr().err


def test_a_plan_check_that_outlives_its_time_is_no_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_judge(monkeypatch, "CLEAR", merge_scout_inputs.Verdict(merge_scout_inputs.CLEAR))

    def late(argv: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
        assert timeout <= mg._BUDGET - mg._SCOUT_RESERVE + mg._SCOUT_START
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(mg, "_exec", late)
    with pytest.raises(mg._Unavailable, match="deadline spent"):
        mg._judge(Path("."), _call(), mg._Deadline())


def test_judge_skips_scout_inputs_on_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _stub_judge(monkeypatch, "OVERLAP", merge_scout_inputs.Verdict(merge_scout_inputs.STALE))
    assert mg._judge(Path("."), _call(), mg._Deadline()) == 2
    assert calls == []


def test_judge_passes_a_clear_scout_verdict_to_the_checks_leg(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _stub_judge(monkeypatch, "CLEAR", merge_scout_inputs.Verdict(merge_scout_inputs.CLEAR, path="no-plan"))
    assert mg._judge(Path("."), _call(), mg._Deadline()) == 0
    assert len(calls) == 1


def _critic_run(conclusion: str) -> dict:
    app = {"slug": "verdict-app", "id": fx.VERDICT_APP_ID}
    return {
        "id": 7,
        "name": "persona-verdict/plan_critic",
        "status": "completed",
        "conclusion": conclusion,
        "started_at": "2026-12-18T10:00:00Z",
        "app": app,
    }


def test_gh_rest_merge_is_gated_like_the_mcp_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """rec-6287: a failed persona-verdict/plan_critic on a plan PR stops the MCP merge, merge_pr and the tripwire alike."""
    import json

    f = fx.Fixture(tmp_path)
    f.set_verdict_source("plan_critic", "actions")
    f.set_verdict_app(fx.VERDICT_APP_ID)
    project = make_fixture_project(tmp_path)
    fx.install_project(project)
    fx.git(project, "init", "-b", "main")
    fx.git(project, "remote", "add", "origin", f.origin_url)
    f.set_github_identity(project)
    sha = f.branch_pr(5, "docs/plans/PLAN-x.yaml", "x\n", name="pr5")
    f.set_checks(sha, [*f.green_runs(), _critic_run("failure")])
    for key, value in {**fx._ENV, "CLAUDE_PROJECT_DIR": str(project), "OTL_PROJECT_ROOT": str(project)}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)
    payload = fx.merge_payload(5, expectedHeadSha=sha)
    mcp = fx.run_shim(project, payload, cwd=tmp_path)
    assert mcp.returncode == 2 and "plan_critic" in mcp.stderr

    calls: list[list[str]] = []

    def runner(argv):  # noqa: ANN001, ANN202
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert merge_pr.main(["--pr", "5", "--sha", sha], runner) == 2 and calls == []
    command = "gh api -X PUT repos/otl-labs/ontheloop/pulls/5/merge -f sha=" + sha
    hook = fx.REAL_ROOT / ".claude" / "hooks" / "merge_tripwire.sh"
    body = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    tripped = subprocess.run(["bash", str(hook)], input=body, capture_output=True, text=True)
    assert tripped.returncode == 2 and "merge_pr" in tripped.stderr

    f.set_checks(sha, [*f.green_runs(fx.VERDICT_APP_ID), _critic_run("success")])
    assert fx.run_shim(project, payload, cwd=tmp_path).returncode == 0
    assert merge_pr.main(["--pr", "5", "--sha", sha], runner) == 0
    assert calls == [
        ["gh", "api", "-X", "PUT", "repos/otl-labs/ontheloop/pulls/5/merge", "-f", f"sha={sha}", "-f", "merge_method=squash"]
    ]


def _gate_project(tmp_path: Path, *, app: bool = True) -> tuple[fx.Fixture, Path]:
    f = fx.Fixture(tmp_path)
    if app:
        f.set_verdict_app(fx.VERDICT_APP_ID)
    project = make_fixture_project(tmp_path)
    fx.install_project(project)
    fx.git(project, "init", "-b", "main")
    fx.git(project, "remote", "add", "origin", f.origin_url)
    f.set_github_identity(project)
    return f, project


def _merge(project: Path, tmp_path: Path, number: int, sha: str) -> subprocess.CompletedProcess:
    return fx.run_shim(project, fx.merge_payload(number, expectedHeadSha=sha), cwd=tmp_path)


def _gate_run(status: str = "completed", conclusion: str | None = "success", app: int = fx.VERDICT_APP_ID) -> dict:
    run = fx.Fixture.green_runs(app)[-1]
    return {**run, "status": status, "conclusion": conclusion}


def test_merge_gate_requires_the_persona_gate_check_from_the_verdict_app(tmp_path: Path) -> None:
    f, project = _gate_project(tmp_path)
    heads = {
        number: f.branch_pr(number, rel, "x\n", name=f"pr{number}")
        for number, rel in ((11, "src/code.py"), (12, "docs/plans/PLAN-x.yaml"), (13, "docs/plans/proof/x.yaml"))
    }
    refused = {
        "absent": [],
        "running": [_gate_run("in_progress", None)],
        "failed": [_gate_run(conclusion="failure")],
        "other app": [_gate_run(app=15368)],
    }
    for number, sha in heads.items():
        for label, runs in refused.items():
            f.set_checks(sha, [*f.green_runs(), *runs])
            r = _merge(project, tmp_path, number, sha)
            assert r.returncode == 2 and "persona-verdict-gate" in r.stderr and "Traceback" not in r.stderr, (label, r.stderr)
            waiting = label != "failed"
            assert ("persona runs have not finished" in r.stderr) is waiting, (label, r.stderr)
            assert ("Fix the check with a new push" in r.stderr) is not waiting, (label, r.stderr)
        f.set_checks(sha, f.green_runs(fx.VERDICT_APP_ID))
        assert _merge(project, tmp_path, number, sha).returncode == 0

    bare, bare_project = _gate_project(tmp_path / "bare", app=False)
    sha = bare.branch_pr(14, "src/code.py", "x\n", name="pr14")
    assert _merge(bare_project, tmp_path, 14, sha).returncode == 0


def _advisory_config(value: str | None) -> str:
    text = fx.config_text(app_id=fx.VERDICT_APP_ID)
    if value is None:
        return text
    return text + f"  - id: gates.code_reviewer.advisory_runs\n    defaults: {{local: {value}, cloud: {value}}}\n"


def test_an_agent_merge_turning_advisory_runs_off_is_refused(tmp_path: Path) -> None:
    f, project = _gate_project(tmp_path)

    def judge(number: int, text: str) -> subprocess.CompletedProcess:
        sha = f.branch_pr(number, fx.CONFIG_REL, text, name=f"pr{number}")
        f.set_checks(sha, f.green_runs(fx.VERDICT_APP_ID))
        return _merge(project, tmp_path, number, sha)

    for number, value in ((21, "disabled"), (22, "off")):
        r = judge(number, _advisory_config(value))
        assert r.returncode == 2 and "turns advisory_runs off for code_reviewer" in r.stderr, r.stderr
    assert judge(23, _advisory_config(None) + "  - id: other.setting\n").returncode == 0
    f.advance_main(fx.CONFIG_REL, _advisory_config("disabled"))
    r = judge(24, _advisory_config("enabled"))
    assert r.returncode == 0, r.stderr
