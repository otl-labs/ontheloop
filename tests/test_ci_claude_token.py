"""Tests for scripts/ci/claude_token.sh.

The stub `aws` records each call; the stub token must never appear in output except on the add-mask line.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "ci" / "claude_token.sh"
PARAMETER = "/secret/agent-platform-claude-code-oauth-token"
STUB_TOKEN = "stub-claude-token-0123456789"  # pragma: allowlist secret

_STUB_AWS = """\
#!/usr/bin/env bash
echo "$*" >> "$AWS_STUB_LOG"
if [ "$1 $2" != "ssm get-parameter" ]; then echo "unexpected aws call: $1 $2" >&2; exit 99; fi
case "$AWS_STUB_BEHAVIOR" in
    ok) printf '%s\\n' "$AWS_STUB_VALUE" ;;
    empty) printf '\\n' ;;
    none) printf 'None\\n' ;;
    fail) echo "AccessDeniedException containing $AWS_STUB_VALUE" >&2; exit 254 ;;
esac
"""

_CHILD = 'printf "child:%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN:-unset}" > "$CHILD_OUT"; exit "${CHILD_RC:-0}"'


@pytest.fixture()
def env(tmp_path: Path) -> dict[str, str]:
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    aws = stub_dir / "aws"
    aws.write_text(_STUB_AWS, encoding="utf-8")
    aws.chmod(0o755)
    for name in ("home", "runner", "cwd"):
        (tmp_path / name).mkdir()
    e = os.environ.copy()
    e.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    e.update(
        PATH=f"{stub_dir}:{e['PATH']}",
        HOME=str(tmp_path / "home"),
        RUNNER_TEMP=str(tmp_path / "runner"),
        GITHUB_ENV=str(tmp_path / "runner" / "github_env"),
        GITHUB_OUTPUT=str(tmp_path / "runner" / "github_output"),
        AWS_STUB_LOG=str(tmp_path / "aws.log"),
        AWS_STUB_BEHAVIOR="ok",
        AWS_STUB_VALUE=STUB_TOKEN,
        CHILD_OUT=str(tmp_path / "child.out"),
    )
    return e


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    cwd = Path(env["CHILD_OUT"]).parent / "cwd"
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, cwd=cwd)


def _calls(env: dict[str, str]) -> list[str]:
    log = Path(env["AWS_STUB_LOG"])
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_run_hands_the_token_to_one_child(env):
    r = _run(env, "run", "--", "bash", "-c", _CHILD)
    assert r.returncode == 0
    assert Path(env["CHILD_OUT"]).read_text(encoding="utf-8").strip() == f"child:{STUB_TOKEN}"
    lines = (r.stdout + r.stderr).splitlines()
    assert [ln for ln in lines if STUB_TOKEN in ln] == [f"::add-mask::{STUB_TOKEN}"]
    calls = _calls(env)
    assert len(calls) == 1 and calls[0].startswith("ssm get-parameter")
    assert f"--name {PARAMETER}" in calls[0] and "--with-decryption" in calls[0]
    for name in ("cwd", "runner", "home"):
        assert not any((Path(env["CHILD_OUT"]).parent / name).rglob("*"))


def test_the_childs_exit_code_is_the_scripts(env):
    env["CHILD_RC"] = "7"
    assert _run(env, "run", "--", "bash", "-c", _CHILD).returncode == 7


@pytest.mark.parametrize("behavior", ["empty", "none", "fail"])
def test_fetch_failure_or_empty_never_runs_the_child(env, behavior):
    env["AWS_STUB_BEHAVIOR"] = behavior
    r = _run(env, "run", "--", "bash", "-c", _CHILD)
    assert r.returncode == 1
    assert STUB_TOKEN not in r.stdout + r.stderr
    assert r.stderr.strip().startswith("claude-token:") and len(r.stderr.strip().splitlines()) == 1
    assert not Path(env["CHILD_OUT"]).exists()


@pytest.mark.parametrize("args", [(), ("run",), ("run", "--"), ("check",), ("run", "bash", "-c", "true")])
def test_any_other_argument_form_prints_the_usage_line(env, args):
    r = _run(env, *args)
    assert r.returncode == 1
    assert r.stderr.strip() == "Usage: claude_token.sh run -- CMD [ARGS...]"
    assert _calls(env) == []
