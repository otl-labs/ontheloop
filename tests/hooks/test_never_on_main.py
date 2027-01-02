"""Subprocess tests for .claude/hooks/never_on_main.py path scoping on main."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.session import protected_action_match

_ROOT = Path(__file__).parent.parent.parent
_HOOK = Path(__file__).parent.parent.parent / ".claude" / "hooks" / "never_on_main.py"
GIT_ENV = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
_PATH_KEY = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *GIT_ENV, "-C", str(repo), *args], capture_output=True, text=True, check=True, timeout=30)
    return done.stdout.strip()


def _run(
    payload: dict | str, cwd: Path, branch: str | None = "main", *, degraded: bool = False
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_HOOK_BRANCH_OVERRIDE", "CLAUDE_PROJECT_DIR", "PYTHONPATH")}
    if not degraded:
        env["CLAUDE_PROJECT_DIR"] = str(cwd.parent / "repo")
    if branch is not None:
        env["CLAUDE_HOOK_BRANCH_OVERRIDE"] = branch
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        ["python3", str(_HOOK)], input=stdin, cwd=cwd, env=env, capture_output=True, text=True, timeout=30, check=False
    )


def _tool(tool: str, path: str | None) -> dict:
    return {"tool_name": tool, "tool_input": {} if path is None else {_PATH_KEY[tool]: path}}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "f.txt").write_text("x", encoding="utf-8")
    _git(root, "add", "f.txt")
    _git(root, "commit", "-q", "-m", "init")
    (root / "scripts").symlink_to(_ROOT / "scripts")
    return root.resolve()


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    d = tmp_path / "outside"
    d.mkdir()
    return d


TOOLS = list(_PATH_KEY)


@pytest.mark.parametrize("tool", TOOLS)
class TestWritesOnMain:
    def test_outside_repo_passes(self, tool: str, repo: Path, outside: Path) -> None:
        assert _run(_tool(tool, str(outside / "m.md")), repo).returncode == 0

    def test_inside_repo_blocked(self, tool: str, repo: Path) -> None:
        assert _run(_tool(tool, str(repo / "f.txt")), repo).returncode == 2

    def test_relative_path_blocked(self, tool: str, repo: Path) -> None:
        assert _run(_tool(tool, "f.txt"), repo).returncode == 2

    def test_dotdot_traversal_into_repo_blocked(self, tool: str, repo: Path, outside: Path) -> None:
        sneaky = f"{outside}/../repo/f.txt"
        assert _run(_tool(tool, sneaky), repo).returncode == 2

    def test_symlink_into_repo_blocked(self, tool: str, repo: Path, outside: Path) -> None:
        link = outside / "link.txt"
        link.symlink_to(repo / "f.txt")
        assert _run(_tool(tool, str(link)), repo).returncode == 2

    def test_missing_path_key_blocked(self, tool: str, repo: Path) -> None:
        assert _run(_tool(tool, None), repo).returncode == 2

    def test_unknown_toplevel_blocked(self, tool: str, outside: Path) -> None:
        assert _run(_tool(tool, str(outside / "m.md")), outside).returncode == 2

    def test_sibling_prefix_path_passes(self, tool: str, repo: Path) -> None:
        sibling = Path(str(repo) + "-x")
        sibling.mkdir()
        assert _run(_tool(tool, str(sibling / "f")), repo).returncode == 0

    def test_off_main_always_passes(self, tool: str, repo: Path) -> None:
        assert _run(_tool(tool, str(repo / "f.txt")), repo, branch="claude/x").returncode == 0

    def test_linked_worktree_path_blocked(self, tool: str, repo: Path, tmp_path: Path) -> None:
        wt = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
        wt = wt.resolve()
        assert _run(_tool(tool, str(wt / "f.txt")), wt).returncode == 2


class TestDenyMessage:
    def test_message_drops_branch_creation_advice(self, repo: Path) -> None:
        result = _run(_tool("Write", str(repo / "f.txt")), repo)
        assert result.returncode == 2
        assert "git-ops.yaml" in result.stderr
        assert "git branch --show-current" in result.stderr
        assert not re.search(r"assigned .?claude/", result.stderr)
        assert "checkout -b claude/" not in result.stderr


class TestBash:
    @pytest.mark.parametrize("command", ["git commit -m x", "git push origin HEAD"])
    def test_commit_push_blocked_on_main(self, command: str, repo: Path) -> None:
        assert _run({"tool_name": "Bash", "tool_input": {"command": command}}, repo).returncode == 2

    def test_status_passes_on_main(self, repo: Path) -> None:
        assert _run({"tool_name": "Bash", "tool_input": {"command": "git status"}}, repo).returncode == 0

    def test_commit_passes_off_main(self, repo: Path) -> None:
        payload = {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
        assert _run(payload, repo, branch="claude/x").returncode == 0


def test_malformed_json_fails_open(repo: Path) -> None:
    assert _run("{not json", repo).returncode == 0


def test_edit_tools_come_from_the_one_home(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location("never_on_main_under_test", _HOOK)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(_ROOT))
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    assert mod._edit_tools() is protected_action_match.EDIT_TOOLS
    assert set(_PATH_KEY) == protected_action_match.EDIT_TOOLS
    read = {"tool_name": "Read", "tool_input": {"file_path": str(repo / "f.txt")}}
    assert _run(read, repo).returncode == 0


def test_degraded_import_still_blocks_on_main(repo: Path) -> None:
    inside = str(repo / "f.txt")
    read = {"tool_name": "Read", "tool_input": {"file_path": inside}}
    done = _run(read, repo, degraded=True)
    assert done.returncode == 2
    assert "HOOK-BLOCK" in done.stderr
    for tool in TOOLS:
        done = _run(_tool(tool, inside), repo, degraded=True)
        assert done.returncode == 2, tool
        assert "HOOK-BLOCK" in done.stderr
    commit = {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
    assert _run(commit, repo, degraded=True).returncode == 2
    assert _run({"tool_name": "Bash", "tool_input": {"command": "ls"}}, repo, degraded=True).returncode == 0
    assert _run(_tool("Edit", inside), repo, branch="claude/x", degraded=True).returncode == 0


REFUSED = [
    "git commit -m x",
    "git push",
    "git push --dry-run origin HEAD",
    "git add -A && git commit -m x",
    "git add -A\ngit commit -m x",
    "ls\n\ngit push origin HEAD",
    "git  commit -m x",
    "git \\\n  commit -m x",
    "git --no-pager commit -m x",
    "git -c user.name='a b' commit -m x",
    "git -C . commit -m x",
    "git --git-dir=.git commit -m x",
    "GIT_DIR=.git git commit -m x",
    "GIT_AUTHOR_NAME='a b' git commit -m x",
    "env X=1 git push",
    "/usr/bin/git commit -m x",
    "timeout 60 git push",
    "(git commit -m x)",
    "if true; then git push; fi",
    "sleep 1 & git commit -m x",
    "true | git commit -F -",
    "bash -c 'git commit -m x'",
    "bash <<'EOF'\ngit commit -m x\nEOF",
    "echo $(git commit -m x)",
    'cd "$SOMEWHERE" && git commit -m x',
    "git commit -m 'x",
    "git merge side",
    "git merge --ff-only origin/main",
    "git merge --continue",
    "git pull",
    "git pull --rebase --ff-only",
    "git cherry-pick side",
    "git cherry-pick --skip",
    "git revert HEAD",
    "git am x.patch",
    "git rebase side",
    "git --attr-source HEAD commit -m x",
    "git pull --ff-only -nr",
    "git pull --ff-only --reb",
    "git pull --ff-only --no-ff-only",
    "git pull origin -- --ff-only",
    "(cd ..); git commit -m x",
    "(cd .. && ls)\ngit push",
    "cd .. | true; git commit -m x",
    "cd .. & git commit -m x",
    "cd ../nope; git commit -m x",
]
ALLOWED = [
    "git status",
    "git fetch origin main",
    "git add -A",
    "git stash",
    "git switch side",
    "git reset --hard origin/main",
    "git update-ref refs/heads/x HEAD",
    "git pull --ff-only",
    "git pull --ff-only origin main",
    "git pull --ff-only --prune --quiet",
    "git merge --abort",
    "git rebase --abort",
    "git cherry-pick --quit",
    "git log --grep=commit",
    "git log --grep commit",
    "git diff --stat push",
    'echo "git commit"',
    "cat <<'EOF'\ngit commit -m x\nEOF",
    "echo 'x",
    "ls",
]


def _shell(command: str, cwd: Path, tool: str = "Bash") -> dict:
    return {"tool_name": tool, "cwd": str(cwd), "tool_input": {"command": command}}


@pytest.mark.parametrize("tool", ["Bash", "Monitor"])
def test_command_forms_on_main(tool: str, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location("never_on_main_forms", _HOOK)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.delenv("CLAUDE_HOOK_BRANCH_OVERRIDE", raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.setattr(sys, "path", list(sys.path))

    def judge(command: str) -> int:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(_shell(command, repo, tool))))
        return int(mod.main())

    assert {c: judge(c) for c in REFUSED + ALLOWED} == dict.fromkeys(REFUSED, 2) | dict.fromkeys(ALLOWED, 0)
    _git(repo, "checkout", "-q", "-b", "side")
    assert [judge(c) for c in REFUSED[:4]] == [0] * 4


def test_both_hook_lists_send_monitor_to_the_guard() -> None:
    for name in (".claude/settings.json", ".claude/hooks/hooks.json"):
        groups = json.loads((_ROOT / name).read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        matchers = [g["matcher"] for g in groups if any("never_on_main.py" in h["command"] for h in g["hooks"])]
        for tool in ["Bash", "Monitor", *TOOLS]:
            assert [m for m in matchers if re.fullmatch(m, tool)], (name, tool)


@pytest.fixture
def sibling(repo: Path) -> Path:
    root = repo.parent / "sibling"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "init")
    return root


def test_call_in_sibling_repo_judged_by_payload_cwd(repo: Path, sibling: Path, outside: Path) -> None:
    """The hook process always runs in the project; the call acts where the payload and the command say."""
    side = repo.parent / "side"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(side))
    inner = repo / "inner"
    inner.mkdir()

    def judge(payload: dict) -> int:
        return _run(payload, repo, branch=None).returncode

    commit = "git commit -m x"
    in_project = [_shell(commit, repo), _shell(commit, inner), _shell(f"cd {repo} && {commit}", sibling)]
    in_project += [_shell(f"git -C {repo} push", outside), _shell("git -C ../repo push", sibling)]
    in_project += [_shell(f"git --git-dir={repo}/.git {commit[4:]}", sibling), _shell("cd inner && git push", repo)]
    in_project += [_tool("Edit", str(repo / "f.txt")) | {"cwd": str(sibling)}, _tool("Edit", "f.txt") | {"cwd": str(repo)}]
    elsewhere = [_shell(commit, sibling), _shell(f"cd {sibling} && {commit}", repo), _shell(f"git -C {sibling} push", repo)]
    elsewhere += [
        _shell(commit, side),
        _shell(f"git -C {side} push", repo),
        _tool("Edit", str(side / "f.txt")) | {"cwd": str(repo)},
    ]
    elsewhere += [_tool("Edit", str(sibling / "f")) | {"cwd": str(repo)}, _tool("Edit", "f") | {"cwd": str(sibling)}]
    elsewhere += [_shell(f"cd {sibling} && git commit -m 'feat(x): a | b'", repo)]
    elsewhere += [_shell(f"mkdir {outside}/new && cd {outside}/new && git init && {commit}", repo)]
    assert [judge(payload) for payload in in_project] == [2] * len(in_project)
    assert [judge(payload) for payload in elsewhere] == [0] * len(elsewhere)
    _git(repo, "checkout", "-q", "-b", "other")
    assert [judge(payload) for payload in in_project] == [0] * len(in_project)


def test_nested_repository_counts_as_the_project(repo: Path) -> None:
    nested = repo / "nested"
    nested.mkdir()
    _git(nested, "init", "-q", "-b", "side")
    assert _run(_tool("Write", str(nested / "f")) | {"cwd": str(repo)}, repo, branch=None).returncode == 2


def test_fast_forward_pull_makes_no_commit(repo: Path, tmp_path: Path) -> None:
    """The one allowed pull form refuses to join two histories, whatever the configuration asks for."""
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(repo), str(clone))
    for where in (repo, clone):
        _git(where, "commit", "-q", "--allow-empty", "-m", where.name)
    before = _git(clone, "rev-parse", "HEAD")
    for rebase in ("true", "false"):
        _git(clone, "config", "pull.rebase", rebase)
        with pytest.raises(subprocess.CalledProcessError):
            _git(clone, "pull", "--ff-only")
        assert _git(clone, "rev-parse", "HEAD") == before


def test_without_the_reader_a_command_that_names_a_verb_is_refused(repo: Path) -> None:
    for command, code in (("git add -A\ngit commit -m x", 2), ("git status", 0), ("ls push", 0)):
        assert _run(_shell(command, repo, "Monitor"), repo, branch=None, degraded=True).returncode == code, command
# timing trial, never merged
