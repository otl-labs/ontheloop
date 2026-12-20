"""merge_pr: the gate decides, the REST call follows only an allow (rec-6287)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.session import merge_pr
from tests.fixtures.project_root import make_fixture_project

SHA = "a" * 40
URL = "https://github.com/o/r.git"


class _Runner:
    def __init__(self, code: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.code = code

    def __call__(self, argv):  # noqa: ANN001, ANN204
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(argv, self.code, "OUT\n", "ERR\n")


def _project(tmp: Path, gate_body: str, url: str = URL) -> Path:
    tmp = make_fixture_project(tmp)
    hooks = tmp / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "merge_gate.sh").write_text(
        f"#!/usr/bin/env bash\ncat > '{tmp}/stdin.json'\necho \"$CLAUDE_PROJECT_DIR\" > '{tmp}/env.txt'\n{gate_body}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    if url:
        subprocess.run(["git", "-C", str(tmp), "remote", "add", "origin", url], check=True)
    return tmp


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    def go(gate_body: str, argv: list[str], *, runner: _Runner | None = None, url: str = URL):  # noqa: ANN202
        project = tmp_path / "project"
        if not project.exists():
            _project(tmp_path, gate_body, url)
        monkeypatch.setenv("OTL_PROJECT_ROOT", str(project))
        monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
        r = runner or _Runner()
        return merge_pr.main(argv, r), r, project

    return go


@pytest.mark.parametrize("gate", ["echo nope >&2; exit 2", "exit 1", "echo m >&2; exit 3"])
def test_gate_refusal_sends_nothing(run, capsys, gate: str) -> None:  # noqa: ANN001
    code, runner, _ = run(gate, ["--pr", "3", "--sha", SHA])
    assert code == 2 and runner.calls == []
    assert "nothing sent" in capsys.readouterr().err


def test_gate_refusal_prints_reason_timeout_and_missing_shim(run, capsys, monkeypatch, tmp_path) -> None:  # noqa: ANN001
    code, _, project = run("echo REASON-X >&2; exit 2", ["--pr", "3", "--sha", SHA])
    assert code == 2 and "REASON-X" in capsys.readouterr().err
    monkeypatch.setattr(merge_pr, "_SHIM_TIMEOUT", 0.2)
    (project / ".claude/hooks/merge_gate.sh").write_text("sleep 5\n", encoding="utf-8")
    runner = _Runner()
    assert merge_pr.main(["--pr", "3", "--sha", SHA], runner) == 2 and runner.calls == []
    assert "unavailable" in capsys.readouterr().err
    (project / ".claude/hooks/merge_gate.sh").unlink()
    monkeypatch.setattr(merge_pr, "_SHIM_TIMEOUT", 30)
    assert merge_pr.main(["--pr", "3", "--sha", SHA], runner) == 2 and runner.calls == []


def test_gate_allow_sends_exact_rest_call(run, capsys, tmp_path) -> None:  # noqa: ANN001
    code, runner, project = run("exit 0", ["--pr", "3", "--sha", SHA, "--message", "msg"])
    assert code == 0
    base = "repos/o/r/pulls/3"
    assert runner.calls == [
        [
            *["gh", "api", "-X", "PUT", f"{base}/merge", "-f", f"sha={SHA}"],
            *["-f", "merge_method=squash", "-f", "commit_message=msg"],
        ]
    ]
    assert (project / "env.txt").read_text(encoding="utf-8").strip() == str(project)
    seen = json.loads((project / "stdin.json").read_text(encoding="utf-8"))
    assert seen["tool_name"] == "mcp__github__merge_pull_request"
    assert seen["tool_input"] == {
        "owner": "o",
        "repo": "r",
        "pullNumber": 3,
        "expectedHeadSha": SHA,
        "merge_method": "squash",
        "commit_message": "msg",
    }
    out = capsys.readouterr()
    assert "OUT" in out.out and "ERR" in out.err
    f = tmp_path / "m.txt"
    f.write_text("from file", encoding="utf-8")
    runner2 = _Runner(code=5)
    assert merge_pr.main(["--pr", "3", "--sha", SHA, "--message-file", str(f)], runner2) == 5
    assert runner2.calls[0][-1] == "commit_message=from file"
    runner3 = _Runner()
    assert merge_pr.main(["--pr", "3", "--sha", SHA], runner3) == 0
    assert "commit_message" not in " ".join(runner3.calls[0])


def test_auto_sends_auto_merge_call(run) -> None:  # noqa: ANN001
    code, runner, project = run("exit 0", ["--pr", "4", "--sha", SHA, "--auto"])
    assert code == 0
    assert runner.calls == [["gh", "api", "-X", "PUT", "repos/o/r/pulls/4/ccr/auto_merge", "-f", "merge_method=squash"]]
    seen = json.loads((project / "stdin.json").read_text(encoding="utf-8"))
    assert seen["tool_name"] == "mcp__github__enable_pr_auto_merge" and "commit_message" not in seen["tool_input"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--pr", "x", "--sha", SHA],
        ["--pr", "0", "--sha", SHA],
        ["--pr", "3", "--sha", "abc"],
        ["--pr", "3", "--sha", "G" * 40],
        ["--pr", "3", "--sha", SHA, "--message", "a", "--message-file", "b"],
        ["--pr", "3", "--sha", SHA, "--message-file", "/nonexistent/zz"],
        ["--pr", "3", "--sha", SHA, "--auto", "--message", "a"],
        ["--pr", "3", "--sha", SHA, "--auto", "--message-file", "b"],
        ["--pr", "3"],
    ],
)
def test_bad_arguments_refused(run, capsys, argv: list[str]) -> None:  # noqa: ANN001
    code, runner, project = run("exit 0", argv)
    assert code == 2 and runner.calls == [] and not (project / "stdin.json").exists()
    assert "usage" in capsys.readouterr().err


@pytest.mark.parametrize("url", ["", "nonsense", "https://github.com/onlyone"])
def test_bad_arguments_refused_unparseable_origin(run, url: str) -> None:  # noqa: ANN001
    code, runner, project = run("exit 0", ["--pr", "3", "--sha", SHA], url=url)
    assert code == 2 and runner.calls == [] and not (project / "stdin.json").exists()


@pytest.mark.parametrize(
    ("url", "want"),
    [
        ("git@github.com:o/r.git", ("o", "r")),
        ("http://local-proxy:1234/git/o/r", ("o", "r")),
        ("https://github.com/o/r.git", ("o", "r")),
        ("", None),
        ("x@y:", None),
    ],
)
def test_parse_origin(url: str, want: tuple[str, str] | None) -> None:
    assert merge_pr.parse_origin(url) == want


def test_gh_runner() -> None:
    done = merge_pr._run_gh(["echo", "hi"])
    assert done.stdout == "hi\n"


def test_no_project_root_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys) -> None:  # noqa: ANN001
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    runner = _Runner()
    assert merge_pr.main(["--pr", "3", "--sha", SHA], runner) == 2 and runner.calls == []
    assert "usage" in capsys.readouterr().err


def test_claude_project_dir_naming_another_directory_refused(run, monkeypatch, tmp_path, capsys) -> None:  # noqa: ANN001
    code, runner, project = run("exit 0", ["--pr", "3", "--sha", SHA])
    assert code == 0
    (project / "stdin.json").unlink()
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(other))
    runner2 = _Runner()
    assert merge_pr.main(["--pr", "3", "--sha", SHA], runner2) == 2 and runner2.calls == []
    assert not (project / "stdin.json").exists()
    err = capsys.readouterr().err
    assert str(other) in err and str(project) in err
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    assert merge_pr.main(["--pr", "3", "--sha", SHA], runner2) == 0
