"""The plugin's playbook line for sessions with no checkout (.claude/hooks/playbook_notice.bash), run through the locator."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[2] / ".claude" / "hooks"


class Session:
    """A plugin root carrying *files* as its playbook, a home and an empty start directory."""

    def __init__(self, base: Path, files: dict[str, str] | None, name: str = "plugin") -> None:
        self.playbook, self.home, self.start = base / name / "coordinator", base / "home", base / "start"
        (base / name / "hooks").mkdir(parents=True)
        for script in ("locate_checkout.bash", "playbook_notice.bash"):
            shutil.copy(HOOKS / script, base / name / "hooks" / script)
        (self.home / ".claude").mkdir(parents=True)
        self.start.mkdir()
        self.locator = base / name / "hooks" / "locate_checkout.bash"
        if files is not None:
            self.playbook.mkdir()
            for file, text in files.items():
                (self.playbook / file).write_text(text, encoding="utf-8")

    def prompt(self, path: str | None = None, home: str | None = None) -> str | None:
        env = {k: v for k, v in os.environ.items() if k != "ONTHELOOP_PROJECT_SETTINGS"}
        env |= {"CLAUDE_PROJECT_DIR": str(self.start), "HOME": str(self.home) if home is None else home}
        env["PATH"] = path or os.environ["PATH"]
        ran = subprocess.run(
            ["bash", str(self.locator), "--notice", "UserPromptSubmit"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            stdin=subprocess.DEVNULL,
            timeout=20,
        )
        assert (ran.returncode, ran.stderr) == (0, "")
        if not ran.stdout:
            return None
        out = json.loads(ran.stdout)["hookSpecificOutput"]
        assert out["hookEventName"] == "UserPromptSubmit"
        return out["additionalContext"]


FILES = {"coordinator.yaml": "rules: one\n", "coordinator-harness-x.yaml": "facts: one\n"}


def version(files: dict[str, str]) -> str:
    return hashlib.sha256("".join(files[name] for name in sorted(files)).encode()).hexdigest()[:12]


def test_a_session_with_no_checkout_is_told_the_playbook_version(tmp_path: Path) -> None:
    session = Session(tmp_path, FILES)
    line = session.prompt()
    assert line is not None and line.startswith(f"[playbook] NEW VERSION {version(FILES)}: ")
    assert f"{session.playbook.resolve()}/coordinator.yaml. " in line


@pytest.mark.parametrize("changed", sorted(FILES))
def test_a_changed_file_is_a_new_version_once_and_the_line_stays(tmp_path: Path, changed: str) -> None:
    session = Session(tmp_path, FILES)
    session.prompt()
    assert (session.prompt() or "").startswith(f"[playbook] version {version(FILES)}: ")
    after = {**FILES, changed: "two\n"}
    (session.playbook / changed).write_text("two\n", encoding="utf-8")
    assert (session.prompt() or "").startswith(f"[playbook] NEW VERSION {version(after)}: ")
    assert (session.prompt() or "").startswith(f"[playbook] version {version(after)}: ")


def test_a_home_that_cannot_hold_the_state_still_gets_the_line(tmp_path: Path) -> None:
    session = Session(tmp_path, FILES)
    (session.home / ".claude").rmdir()
    for _ in range(2):
        assert (session.prompt() or "").startswith(f"[playbook] NEW VERSION {version(FILES)}: ")


def test_an_empty_home_still_gets_the_line(tmp_path: Path) -> None:
    assert (Session(tmp_path, FILES).prompt(home="") or "").startswith(f"[playbook] NEW VERSION {version(FILES)}: ")


@pytest.mark.parametrize("files", [None, {"coordinator-harness-x.yaml": "facts: one\n"}])
def test_a_plugin_without_the_playbook_says_nothing(tmp_path: Path, files: dict[str, str] | None) -> None:
    assert Session(tmp_path, files).prompt() is None


def _tools(tmp_path: Path, *names: str) -> Path:
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in names:
        (tools / name).symlink_to(shutil.which(name) or name)
    return tools


def test_a_shell_without_sha256sum_gets_the_same_version(tmp_path: Path) -> None:
    line = Session(tmp_path, FILES).prompt(str(_tools(tmp_path, "bash", "cat", "python3")))
    assert line is not None and line.startswith(f"[playbook] NEW VERSION {version(FILES)}: ")


@pytest.mark.parametrize("python", ["exit 1", "exit 0", "echo Traceback: no", None])
def test_no_digest_says_nothing(tmp_path: Path, python: str | None) -> None:
    tools = _tools(tmp_path, "bash", "cat")
    if python is not None:
        (tools / "python3").write_text(f"#!{tools}/bash\n{python}\n", encoding="utf-8")
        (tools / "python3").chmod(0o755)
    assert Session(tmp_path, FILES).prompt(str(tools)) is None


def test_a_path_the_shell_or_printf_could_expand_is_printed_as_it_is(tmp_path: Path) -> None:
    assert f"{tmp_path.resolve()}/a%s$HOME`b`/coordinator/" in (Session(tmp_path, FILES, name="a%s$HOME`b`").prompt() or "")


@pytest.mark.parametrize("name", ['a"b', "a\\b", "a\nb", "a\x01b", "a\x7fb", "caf\u00e9"])
def test_a_path_that_could_break_the_json_says_nothing(tmp_path: Path, name: str) -> None:
    assert Session(tmp_path, FILES, name=name).prompt() is None


def test_a_playbook_file_that_cannot_be_read_says_nothing(tmp_path: Path) -> None:
    session = Session(tmp_path, FILES)
    (session.playbook / "coordinator-harness-y.yaml").mkdir()
    assert session.prompt() is None


def test_a_session_with_a_checkout_is_told_nothing(tmp_path: Path) -> None:
    session = Session(tmp_path, FILES)
    manifest = session.start / "clone" / ".claude" / ".claude-plugin"
    manifest.mkdir(parents=True)
    (manifest / "plugin.json").write_text('{"name": "ontheloop"}\n', encoding="utf-8")
    assert session.prompt() is None
