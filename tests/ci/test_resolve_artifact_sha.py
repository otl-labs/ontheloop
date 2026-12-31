"""The apply run names the Lambda packages of the merged pull request's head, or of its own commit on a dispatch."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ci/resolve_artifact_sha.sh"


def _resolve(tmp_path: Path, event: str, answer: str) -> subprocess.CompletedProcess[str]:
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/bash\n{answer}\n", encoding="utf-8")
    gh.chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}/usr/bin:/bin", "GITHUB_EVENT_NAME": event, "REPO": "o/r", "SHA": "merged"}
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)


@pytest.mark.parametrize(("event", "expected"), [("push", "value=head\n"), ("workflow_dispatch", "value=merged\n")])
def test_the_sha_follows_the_event(tmp_path: Path, event: str, expected: str) -> None:
    done = _resolve(tmp_path, event, "echo head")
    assert (done.returncode, done.stdout) == (0, expected)


@pytest.mark.parametrize("answer", ["echo null", "echo", "exit 1"])
def test_a_push_with_no_pull_request_fails(tmp_path: Path, answer: str) -> None:
    done = _resolve(tmp_path, "push", answer)
    assert done.returncode == 1
    assert done.stdout == ""
    assert "No originating PR" in done.stderr
