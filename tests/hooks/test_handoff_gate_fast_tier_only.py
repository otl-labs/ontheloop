"""The push gate asks for no local full-run evidence; destination, form and remote-write refusals stay."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.session import handoff_evidence

_REPO_ROOT = Path(__file__).parent.parent.parent
_HOOK_PATH = _REPO_ROOT / ".claude" / "hooks" / "handoff_evidence_gate.py"

_spec = importlib.util.spec_from_file_location("handoff_evidence_gate_fast_tier", _HOOK_PATH)
_hook_mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(_hook_mod)  # type: ignore[union-attr]

_GIT_ENV = ["-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _make_worktree(tmp_path: Path, branch: str = "claude/feature") -> Path:
    """A scratch clone with a bare origin, and a worktree on `branch` holding one code commit and no evidence."""
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(["init", "--bare", "-b", "main"], cwd=origin)
    work = tmp_path / "work"
    work.mkdir()
    _git(["init", "-b", "main"], cwd=work)
    _git(["remote", "add", "origin", str(origin)], cwd=work)
    (work / "docs" / "contracts").mkdir(parents=True)
    (work / "docs" / "contracts" / "git-ops.yaml").write_text(
        "branching_topology:\n  agent_branch_prefixes: [claude/, agent/]\n"
        "handoff_evidence_gate:\n  exempt_path_globs: ['docs/plans/*']\n  never_exempt_paths: []\n",
        encoding="utf-8",
    )
    _git(["add", "-A"], cwd=work)
    _git([*_GIT_ENV, "commit", "-m", "initial"], cwd=work)
    _git(["push", "-u", "origin", "main"], cwd=work)
    worktree = tmp_path / "wt"
    _git(["worktree", "add", "-b", branch, str(worktree), "main"], cwd=work)
    (worktree / "src").mkdir()
    (worktree / "src" / "thing.py").write_text("print(1)\n", encoding="utf-8")
    _git(["add", "-A"], cwd=worktree)
    _git([*_GIT_ENV, "commit", "-m", "change"], cwd=worktree)
    return worktree


def _run_adapter(command: str, monkeypatch: pytest.MonkeyPatch) -> tuple[int, str]:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(_REPO_ROOT))
    monkeypatch.setattr(sys, "path", list(sys.path))
    stderr = io.StringIO()
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    with (
        patch("sys.stdin", io.StringIO(json.dumps(payload))),
        patch("sys.stdout", io.StringIO()),
        patch("sys.stderr", stderr),
    ):
        rc = _hook_mod.main()
    return rc, stderr.getvalue()


def test_ready_push_needs_no_full_tier_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    worktree = _make_worktree(tmp_path)
    rc, err = _run_adapter(f"git -C {worktree} push -u origin HEAD", monkeypatch)
    assert (rc, err) == (0, "")


def test_destination_and_form_refusals_stay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    worktree = _make_worktree(tmp_path)
    rc, err = _run_adapter(f"git -C {worktree} push origin HEAD:main", monkeypatch)
    assert rc == 2
    assert "handoff-evidence-gate: destination:" in err
    rc, err = _run_adapter(f"git -C {worktree} push --force origin claude/feature", monkeypatch)
    assert rc == 2
    assert "handoff-evidence-gate: non_canonical:" in err


def test_remote_write_of_other_paths_still_refused(tmp_path: Path) -> None:
    worktree = _make_worktree(tmp_path)
    verdict = handoff_evidence.decide_remote_write(worktree, "claude/feature", ["src/thing.py"])
    assert (verdict.kind, verdict.rule) == ("deny", "remote_write_not_exempt")
