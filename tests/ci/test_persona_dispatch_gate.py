"""Truth table for scripts/ci/persona_dispatch_gate.py (Decision 205 cl.1)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.ci import persona_dispatch_gate as gate

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE = REPO_ROOT / "scripts" / "ci" / "persona_dispatch_gate.py"
REPO = "org/repo"

WATCHED_WORKFLOW = """name: ci-rca
on:
  workflow_run:
    workflows: ["Upstream CI"]
    types: [completed]
"""
UPSTREAM_WORKFLOW = 'name: "Upstream CI"\non: push\njobs: {}\n'
OTHER_WORKFLOW = "name: Other\non: push\njobs: {}\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/ci-rca.yml").write_text(WATCHED_WORKFLOW, encoding="utf-8")
    (tmp_path / ".github/workflows/up.yml").write_text(UPSTREAM_WORKFLOW, encoding="utf-8")
    (tmp_path / ".github/workflows/other.yml").write_text(OTHER_WORKFLOW, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    summary = tmp_path / "summary"
    for key in ("GITHUB_EVENT_NAME", "GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    return tmp_path


def _event(tmp, sender="User", default="main"):
    path = tmp / "event.json"
    path.write_text(json.dumps({"sender": {"type": sender}, "repository": {"default_branch": default}}))
    return str(path)


def _set(monkeypatch, tmp, name="workflow_dispatch", sender="User", actor="alice", triggering=None):
    monkeypatch.setenv("GITHUB_EVENT_NAME", name)
    monkeypatch.setenv("GITHUB_EVENT_PATH", _event(tmp, sender))
    monkeypatch.setenv("GITHUB_ACTOR", actor)
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", triggering or actor)


def _run_file(tmp, **kw):
    run = {
        "repository": {"full_name": REPO},
        "head_branch": "main",
        "path": ".github/workflows/up.yml@refs/heads/main",
        "conclusion": "failure",
        "status": "completed",
    }
    run.update(kw)
    path = tmp / "run.json"
    path.write_text(json.dumps(run))
    return str(path)


def _jobs_file(tmp, jobs):
    path = tmp / "jobs.json"
    path.write_text(json.dumps({"jobs": jobs}))
    return str(path)


def _out(tmp):
    return (tmp / "out").read_text() if (tmp / "out").exists() else ""


def _own(tmp, run, jobs=None):
    argv = ["--own-failure", "--run-json", run, "--watched-from", ".github/workflows/ci-rca.yml"]
    if jobs:
        argv += ["--jobs-json", jobs]
    return argv


@pytest.mark.parametrize("name", ["push", "pull_request", "workflow_run"])
def test_non_dispatch_events_pass(env, monkeypatch, name, capsys):
    _set(monkeypatch, env, name=name, sender="Bot", actor="x[bot]")
    assert gate.main([]) == 0
    assert "refused=false" in _out(env)


def _lookup(monkeypatch, roles):
    """Stub the permission read: roles maps login -> (role_name, user id); an absent login answers 404."""
    from scripts.personas import resolve_pr

    def fake(method, url, token, body=None, accept=""):
        login = url.rsplit("/permission", 1)[0].rsplit("/", 1)[1]
        if roles is None:
            raise OSError("network down")
        if login not in roles:
            return 404, b"{}"
        role, uid = roles[login]
        payload = {"role_name": role, "user": {"login": login, **({} if uid is None else {"id": uid})}}
        return 200, json.dumps(payload).encode()

    monkeypatch.setattr(resolve_pr, "request", fake)


def _agent_row(tmp, value):
    if value == "missing":
        return str(tmp / "no-cfg")
    from scripts.paths import contract_rel

    cfg = tmp / "cfg" / contract_rel("project-configuration.yaml")
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        f"settings:\n  - id: gates.agent_user.id\n    defaults: {{local: {value}, cloud: {value}}}\n", encoding="utf-8"
    )
    return str(tmp / "cfg")


def _dispatch(env, monkeypatch, sender_login, sender_id, triggering=None, token="t"):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    path = env / "event.json"
    path.write_text(json.dumps({"sender": {"type": "User", "login": sender_login, "id": sender_id}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    monkeypatch.setenv("GITHUB_ACTOR", sender_login)
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", triggering or sender_login)
    if token:
        monkeypatch.setenv("GH_TOKEN", token)
    else:
        monkeypatch.delenv("GH_TOKEN", raising=False)


ROLES = {
    "boss": ("admin", 1),
    "mnt": ("maintain", 2),
    "agent": ("write", 9),
    "agent-read": ("read", 9),
    "other": ("write", 10),
    "agentadmin": ("admin", 9),
    "noid": ("write", None),
}


@pytest.mark.parametrize(
    ("sender", "sid", "rerunner", "row", "expected"),
    [
        ("boss", 1, None, 9, True),
        ("mnt", 2, None, 9, True),
        ("agent", 9, None, 9, True),
        ("agent", 9, "boss", 9, True),
        ("boss", 1, "agent", 9, True),
        ("agentadmin", 9, None, 9, True),
        ("agent", 9, None, "missing", False),
        ("boss", 1, None, "missing", True),
        ("other", 10, None, 9, False),
        ("agent-read", 9, None, 9, False),
        ("agent", 9, None, "null", False),
        ("boss", 1, None, "null", True),
        ("agent", 9, "other", 9, False),
        ("boss", 1, "other", 9, False),
        ("agent", 9, "noid", 9, False),
        ("agent", None, None, 9, False),
        ("agent", 8, None, 9, False),
        ("ghost", 5, None, 9, False),
    ],
)
def test_dispatch_admission_follows_the_decision_205_identity_rule(
    env, monkeypatch, capsys, sender, sid, rerunner, row, expected
):
    _lookup(monkeypatch, ROLES)
    _dispatch(env, monkeypatch, sender, sid, rerunner)
    assert gate.main(["--root", _agent_row(env, row)]) == (0 if expected else 1)
    out = capsys.readouterr()
    assert ("refused=false" in _out(env)) is expected
    if expected:
        assert f"PERSONA_DISPATCH_ADMITTED: user {sender} {rerunner or sender}" in out.out
    else:
        assert "PERSONA_DISPATCH_REFUSED" in out.err


def test_dispatch_lookup_error_and_missing_token_refuse(env, monkeypatch):
    _lookup(monkeypatch, None)
    _dispatch(env, monkeypatch, "boss", 1)
    assert gate.main(["--root", _agent_row(env, 9)]) == 1
    _lookup(monkeypatch, ROLES)
    _dispatch(env, monkeypatch, "boss", 1, token="")
    assert gate.main(["--root", _agent_row(env, 9)]) == 1


def test_user_dispatch_admitted(env, monkeypatch, capsys):
    _lookup(monkeypatch, {"alice": ("admin", 3)})
    _set(monkeypatch, env, sender="User", actor="alice")
    (env / "event.json").write_text(json.dumps({"sender": {"type": "User", "login": "alice", "id": 3}}))
    monkeypatch.setenv("GH_TOKEN", "t")
    assert gate.main([]) == 0
    assert "PERSONA_DISPATCH_ADMITTED: user alice alice" in capsys.readouterr().out
    assert "refused=false" in _out(env)


def test_bot_sender_refused(env, monkeypatch, capsys):
    _set(monkeypatch, env, sender="Bot", actor="app[bot]")
    assert gate.main([]) == 1
    assert "PERSONA_DISPATCH_REFUSED:" in capsys.readouterr().err
    assert "refused=true" in _out(env)
    assert "PERSONA_DISPATCH_REFUSED" in (env / "summary").read_text()


def test_user_sender_with_bot_rerunner_refused(env, monkeypatch):
    _set(monkeypatch, env, actor="alice", triggering="renovate[bot]")
    assert gate.main([]) == 1
    assert "refused=true" in _out(env)


def test_missing_event_file_refused(env, monkeypatch):
    _set(monkeypatch, env)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(env / "nope.json"))
    assert gate.main([]) == 1
    assert "refused=true" in _out(env)


def _bot(monkeypatch, env):
    _set(monkeypatch, env, sender="Bot", actor="github-actions[bot]")


def test_own_failure_completed_failed_run_admitted(env, monkeypatch, capsys):
    _bot(monkeypatch, env)
    assert gate.main(_own(env, _run_file(env))) == 0
    assert "PERSONA_DISPATCH_ADMITTED: own-failure github-actions[bot]" in capsys.readouterr().out
    assert "refused=false" in _out(env)


def test_own_failure_in_progress_with_failed_job_admitted(env, monkeypatch):
    _bot(monkeypatch, env)
    run = _run_file(env, conclusion=None, status="in_progress")
    jobs = _jobs_file(env, [{"conclusion": "failure", "steps": []}])
    assert gate.main(_own(env, run, jobs)) == 0


def test_own_failure_in_progress_job_with_failed_step_admitted(env, monkeypatch):
    _bot(monkeypatch, env)
    run = _run_file(env, conclusion=None, status="in_progress")
    jobs = _jobs_file(env, [{"conclusion": None, "steps": [{"conclusion": "success"}, {"conclusion": "failure"}]}])
    assert gate.main(_own(env, run, jobs)) == 0


@pytest.mark.parametrize(
    "run_kw",
    [
        {"repository": {"full_name": "other/repo"}},
        {"head_branch": "feature"},
        {"path": ".github/workflows/other.yml@refs/heads/main"},
        {"conclusion": "success"},
        {"path": ".github/workflows/missing.yml@refs/heads/main"},
        {"path": "not/a/workflow.yml"},
    ],
)
def test_own_failure_non_qualifying_run_refused(env, monkeypatch, run_kw):
    _bot(monkeypatch, env)
    assert gate.main(_own(env, _run_file(env, **run_kw))) == 1
    assert "refused=true" in _out(env)


def test_own_failure_in_progress_without_failure_refused(env, monkeypatch):
    _bot(monkeypatch, env)
    run = _run_file(env, conclusion=None, status="in_progress")
    jobs = _jobs_file(env, [{"conclusion": None, "steps": [{"conclusion": "success"}]}])
    assert gate.main(_own(env, run, jobs)) == 1


def test_own_failure_unreadable_run_refused(env, monkeypatch):
    _bot(monkeypatch, env)
    assert gate.main(_own(env, str(env / "missing.json"))) == 1


def test_own_failure_in_progress_missing_jobs_refused(env, monkeypatch):
    _bot(monkeypatch, env)
    run = _run_file(env, conclusion=None, status="in_progress")
    assert gate.main(_own(env, run)) == 1


def test_own_failure_wrong_actor_refused(env, monkeypatch):
    _set(monkeypatch, env, sender="Bot", actor="other-app[bot]")
    assert gate.main(_own(env, _run_file(env))) == 1


def test_bot_refused_without_own_failure_flag(env, monkeypatch):
    _bot(monkeypatch, env)
    assert gate.main([]) == 1


def test_injected_exception_exits_2_with_error_marker(env, monkeypatch, capsys):
    _set(monkeypatch, env)

    def boom(_args):
        raise RuntimeError("x")

    monkeypatch.setattr(gate, "decide", boom)
    assert gate.main([]) == 2
    err = capsys.readouterr().err
    assert "PERSONA_DISPATCH_GATE_ERROR: RuntimeError" in err
    assert "PERSONA_DISPATCH_REFUSED" not in err
    assert _out(env) == ""


def test_module_scope_imports_are_stdlib_only():
    tree = ast.parse(GATE.read_text(encoding="utf-8"))
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    assert names <= set(sys.stdlib_module_names)


def test_push_and_user_dispatch_run_under_python_without_yaml(tmp_path, env, monkeypatch):
    block = tmp_path / "block"
    block.mkdir()
    (block / "yaml.py").write_text("raise ImportError('blocked')\n", encoding="utf-8")
    event = tmp_path / "event2.json"
    event.write_text(json.dumps({"sender": {"type": "User"}}))
    out = tmp_path / "out-push"
    child = {
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(block),
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_ACTOR": "alice",
        "GITHUB_TRIGGERING_ACTOR": "alice",
        "GITHUB_OUTPUT": str(out),
    }
    res = subprocess.run([sys.executable, "-I", str(GATE)], env=child, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert "refused=false" in out.read_text()
    _lookup(monkeypatch, ROLES)
    cfg = _agent_row(env, 9)
    for mod in [m for m in sys.modules if m == "scripts.session.merge_checks" or m.startswith(("ontheloop", "scripts.paths"))]:
        monkeypatch.delitem(sys.modules, mod)
    monkeypatch.setitem(sys.modules, "yaml", None)
    _dispatch(env, monkeypatch, "agent", 9)
    assert gate.main(["--root", cfg]) == 1
    assert "refused=true" in _out(env)
    (env / "out").unlink()
    _dispatch(env, monkeypatch, "boss", 1)
    assert gate.main(["--root", cfg]) == 0
    _dispatch(env, monkeypatch, "boss", 1, token="")
    assert gate.main(["--root", cfg]) == 1


GATE_WORKFLOWS = (
    ".github/workflows/subagent-review-smoke.yml",
    ".github/workflows/terraform-apply-sandbox.yml",
    ".github/workflows/reconcile.yml",
    ".github/workflows/ci-rca.yml",
)


def test_every_dispatch_gate_step_passes_token_and_root():
    import re

    import yaml

    seen = 0
    for rel in GATE_WORKFLOWS:
        doc = yaml.safe_load((REPO_ROOT / rel).read_text(encoding="utf-8"))
        for job in doc["jobs"].values():
            setup = any("setup-python" in str(st.get("uses", "")) for st in job.get("steps", []))
            for st in job.get("steps", []):
                run = str(st.get("run", ""))
                if "persona_dispatch_gate.py" not in run:
                    continue
                seen += 1
                env = st.get("env") or {}
                assert "GH_TOKEN" in env, (rel, st["name"])
                root = re.search(r"--root\s+(\S+)", run)
                assert root, (rel, st["name"])
                norm = lambda v: str(v).replace("${{ github.workspace }}", ".").replace("$GITHUB_WORKSPACE", ".").strip("\"'")  # noqa: E731
                path = re.search(r"PYTHONPATH=(\S+)", run)
                pythonpath = path.group(1) if path else env.get("PYTHONPATH")
                assert pythonpath is not None, (rel, st["name"])
                assert norm(pythonpath) == norm(root.group(1)), (rel, st["name"])
                if setup and "bin/venv-python" not in run:
                    assert re.search(r"pip install .*pyyaml.* -c \S*requirements\.txt", run), (rel, st["name"])
    assert seen >= len(GATE_WORKFLOWS)
