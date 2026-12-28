"""rec-6303: the capture pin hook reads project.ref from ontheloop/project.yaml through the stdlib settings reader."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.paths import roots

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "session_start_log_turn.sh"
READER = ROOT / "scripts" / "settings" / "read_setting.py"
REF_PREFIX = "[session_start_log_turn] capture pin project_ref="
FACTS = re.compile(r"^\[session_start_log_turn\] capture pin checkout=\S+ base=\S+ dirty=\S+$")


def _checkout(tmp_path: Path, project: str | None, *, shim: bool = True) -> Path:
    repo = tmp_path / "repo"
    (repo / ".claude" / "hooks").mkdir(parents=True)
    (repo / "scripts" / "settings").mkdir(parents=True)
    (repo / "bin").mkdir()
    shutil.copy(HOOK, repo / ".claude" / "hooks" / HOOK.name)
    shutil.copy(READER, repo / "scripts" / "settings" / READER.name)
    if shim:
        (repo / "bin" / "venv-python").symlink_to(sys.executable)
    if project is not None:
        (repo / "ontheloop").mkdir()
        (repo / "ontheloop" / "project.yaml").write_text(project, encoding="utf-8")
    return repo


def _run(repo: Path, *args: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if path is not None:
        env["PATH"] = path
    return subprocess.run(
        ["bash", str(repo / ".claude" / "hooks" / HOOK.name), *args],
        stdin=subprocess.DEVNULL,
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _ref_lines(done: subprocess.CompletedProcess[str]) -> list[str]:
    assert (done.returncode, done.stdout) == (0, "")
    lines = done.stderr.splitlines()
    assert len(lines) in (1, 2) and FACTS.match(lines[0]), done.stderr
    return lines[1:]


def test_pin_reads_project_ref_from_project_file(tmp_path: Path) -> None:
    repo = _checkout(tmp_path, "project:\n  ref: example/project\n")
    assert _ref_lines(_run(repo)) == [REF_PREFIX + "example/project"]


def test_a_passed_flag_is_ignored(tmp_path: Path) -> None:
    repo = _checkout(tmp_path, "project:\n  ref: example/project\n")
    assert _ref_lines(_run(repo, "--project-ref=other/ref")) == [REF_PREFIX + "example/project"]
    bare = _checkout(tmp_path / "bare", "clouds:\n  aws:\n    region: eu-west-2\n")
    assert _ref_lines(_run(bare, "--project-ref=other/ref")) == []


@pytest.mark.parametrize(
    "project",
    [
        "clouds:\n  aws:\n    region: eu-west-2\n",
        None,
        "project: [\n",
        "project:\n  ref: true\n",
        "project:\n  ref: 123\n",
        "project:\n  ref: null\n",
        "project:\n  ref:\n    - a\n",
        "project:\n  ref: |\n    text\n",
        "project:\n  ref: 'quoted'\n",
        "project:\n  ref: {a: b}\n",
        "project:\n  ref: has space\n",
        "project:\n  ref: -lead\n",
        "project:\n  ref: a\n  ref: b\n",
    ],
)
def test_no_ref_line_when_the_read_fails(tmp_path: Path, project: str | None) -> None:
    repo = _checkout(tmp_path, project)
    assert _ref_lines(_run(repo)) == []


def test_no_ref_line_without_a_working_interpreter(tmp_path: Path) -> None:
    repo = _checkout(tmp_path, "project:\n  ref: example/project\n", shim=False)
    empty = tmp_path / "empty"
    empty.mkdir()
    for name in ("bash", "git", "dirname"):
        tool = shutil.which(name)
        assert tool
        (empty / name).symlink_to(tool)
    assert _ref_lines(_run(repo, path=str(empty))) == []


def test_project_ref_row_is_resolved_at_the_project_file() -> None:
    from scripts.settings.current_homes import load_current_homes  # noqa: PLC0415

    rows = yaml.safe_load((ROOT / "docs" / "contracts" / "project-configuration.yaml").read_text(encoding="utf-8"))["settings"]
    row = next(r for r in rows if r["id"] == "project.ref")
    home = load_current_homes()["project.ref"]
    assert (home["status"], home["current_home"], home["owning_item"]) == ("resolved", "ontheloop/project.yaml", "T4.40:c33")
    assert "layers" not in row


def test_project_ref_row_loads_from_a_project_file_only_root(tmp_path: Path) -> None:
    from scripts.settings import load  # noqa: PLC0415

    (tmp_path / "ontheloop").mkdir()
    (tmp_path / "ontheloop" / "project.yaml").write_text(
        "schema_version: 1\nproject:\n  ref: example/project\n", encoding="utf-8"
    )
    resolved = load(tmp_path, substrate="ci").get("project.ref")
    assert (resolved.value, resolved.layer) == ("example/project", "project_file")


def test_hook_settings_path_equals_the_registry_project_file() -> None:
    body = HOOK.read_text(encoding="utf-8")
    match = re.search(r'"\$repo/([^"]+)" project\.ref', body)
    assert match
    assert match.group(1) == roots._files(roots.release_root()).project_file
