"""The wording check writes the files a build would regenerate (scripts/roadmap/wording_check_derived.py)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.roadmap import plan_wording_check as pwc
from scripts.roadmap import wording_check_derived as wcd
from scripts.session import coordinator_copy

_PLAYBOOK = coordinator_copy.CONTRACT
_COPY = (coordinator_copy.PLUGIN_COPY / "coordinator.yaml").as_posix()
_TABLE = "docs/contracts/mechanical-conflicts.yaml"
_GENERATOR = "bin/venv-python -m scripts.session.coordinator_copy plugin"
_VALIDATE = ["bin/venv-python", "-m", "scripts.validate", "--pre"]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _table(files: dict[str, str]) -> str:
    rows = [{"path": path, "generator": command} for path, command in files.items()]
    return yaml.safe_dump(
        {"classes": {"derived": {"files": rows}, "roster": {"files": []}, "decision_numbering": {"files": []}}}
    )


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    for key, value in {"user.email": "t@example.com", "user.name": "t", "commit.gpgsign": "false"}.items():
        _git(main, "config", key, value)
    _write(main, ".gitignore", "logs/debug/\n")
    _write(main, _PLAYBOOK, "halts: one\n")
    _write(main, _COPY, "halts: one\n")
    _write(main, _TABLE, _table({_COPY: _GENERATOR}))
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "base")
    _git(main, "update-ref", "refs/remotes/origin/main", "HEAD")
    scratch = tmp_path / "scratch"
    _git(main, "worktree", "add", "-q", "--detach", str(scratch), "HEAD")
    return scratch


class Runner:
    """Runs the real copy generator in the tree; stands in for validate --pre, which passes when the two files match."""

    def __init__(self, generator_rc: int = 0) -> None:
        self.generator_rc = generator_rc
        self.commands: list[list[str]] = []

    def __call__(self, cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
        self.commands.append(cmd)
        if "scripts.session.coordinator_copy" in cmd:
            if self.generator_rc == 0:
                coordinator_copy.plugin(cwd)
            return subprocess.CompletedProcess(cmd, self.generator_rc, "", "copy refused" if self.generator_rc else "")
        assert cmd == _VALIDATE
        _write(cwd, "logs/debug/selection-manifest.json", json.dumps({"sha": _git(cwd, "rev-parse", "HEAD"), "capped": False}))
        same = (cwd / _PLAYBOOK).read_bytes() == (cwd / _COPY).read_bytes()
        return subprocess.CompletedProcess(cmd, 0 if same else 1, "" if same else "FAIL: the copy differs\n", "")


def _check(tmp_path: Path, tree: Path, runner: Runner, file: str = _PLAYBOOK, after: str = "halts: two\n") -> pwc.Result:
    block = {"id": "b1", "file": file, "before": "halts: one\n", "after": after}
    sidecar = tmp_path / "sidecar.yaml"
    sidecar.write_text(
        yaml.safe_dump({"schema_version": 1, "slug": "demo", "tldr": "Why.", "blocks": [block]}), encoding="utf-8"
    )
    return pwc.run("demo", tree, sidecar, runner)


def test_the_plugin_copy_is_written_with_coordinator_wording(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: two\n")
    first = _check(tmp_path, tree, Runner())
    assert (first.verdict, first.reason) == ("PASS", "")
    assert (tree / _COPY).read_text(encoding="utf-8") == "halts: two\n"
    assert _check(tmp_path, tree, Runner()).verdict == "PASS", "the written copy is admitted on a second run"


def test_a_hand_edited_copy_is_replaced_by_its_generator(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: two\n")
    _write(tree, _COPY, "halts: never\n")
    assert _check(tmp_path, tree, Runner()).verdict == "PASS"
    assert (tree / _COPY).read_text(encoding="utf-8") == "halts: two\n"


def test_words_that_differ_from_the_approved_ones_still_fail_before_any_generator(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: three\n")
    _write(tree, _COPY, "halts: three\n")
    runner = Runner()
    result = _check(tmp_path, tree, runner)
    assert result.verdict == "FAIL" and "does not verify" in result.reason and _PLAYBOOK in result.reason
    assert runner.commands == []


def test_a_change_outside_the_table_is_still_refused(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: two\n")
    _write(tree, f"{_COPY}.bak", "x\n")
    result = _check(tmp_path, tree, Runner())
    assert result.verdict == "FAIL" and "outside the sidecar" in result.reason and f"{_COPY}.bak" in result.reason


def test_a_hand_edited_table_cannot_admit_itself_and_another_file(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: two\n")
    _write(tree, "stray.txt", "x\n")
    _write(tree, _TABLE, _table({_COPY: _GENERATOR, _TABLE: _GENERATOR, "stray.txt": _GENERATOR}))
    result = _check(tmp_path, tree, Runner())
    assert result.verdict == "FAIL" and "outside the sidecar" in result.reason and _TABLE in result.reason


def test_a_file_a_generator_writes_outside_the_table_is_still_refused(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: two\n")

    class Stray(Runner):
        def __call__(self, cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
            if cmd != _VALIDATE:
                _write(cwd, "stray.txt", "x\n")
            return super().__call__(cmd, cwd, timeout)

    runner = Stray()
    result = _check(tmp_path, tree, runner)
    assert result.verdict == "FAIL" and "outside the sidecar" in result.reason and "stray.txt" in result.reason
    assert _VALIDATE not in runner.commands


def test_approved_words_in_a_generated_file_that_its_generator_rewrites_fail(tmp_path: Path, tree: Path) -> None:
    _write(tree, _COPY, "halts: two\n")
    runner = Runner()
    result = _check(tmp_path, tree, runner, file=_COPY)
    assert result.verdict == "FAIL" and "does not verify" in result.reason and _COPY in result.reason
    assert _VALIDATE not in runner.commands


def test_a_failing_generator_is_a_fail_that_names_it(tmp_path: Path, tree: Path) -> None:
    _write(tree, _PLAYBOOK, "halts: two\n")
    runner = Runner(generator_rc=1)
    result = _check(tmp_path, tree, runner)
    assert result.verdict == "FAIL" and _GENERATOR in result.reason and "copy refused" in result.reason
    assert _VALIDATE not in runner.commands


def test_a_table_that_cannot_be_read_is_a_fail(tmp_path: Path, tree: Path) -> None:
    _write(tree, _TABLE, "classes: {}\n")
    result = _check(tmp_path, tree, Runner())
    assert result.verdict == "FAIL" and "table of generated files cannot be read" in result.reason


def test_each_generator_runs_once_and_a_project_without_the_table_runs_none(tmp_path: Path) -> None:
    ran: list[list[str]] = []

    def runner(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert wcd.generators(tmp_path) == {}
    _write(tmp_path, _TABLE, _table({"a": _GENERATOR, "b": _GENERATOR, "c": "bin/venv-python x.py"}))
    wcd.settle(tmp_path, wcd.generators(tmp_path).values(), runner, 5)
    assert ran == [_GENERATOR.split(), ["bin/venv-python", "x.py"]]


@pytest.mark.parametrize(
    ("raised", "reason"), [(subprocess.TimeoutExpired("x", 5), "timed out after 5 s"), (OSError("no venv"), "could not start")]
)
def test_a_generator_that_hangs_or_cannot_start_is_a_reason(tmp_path: Path, raised: Exception, reason: str) -> None:
    def runner(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
        raise raised

    with pytest.raises(wcd.DerivedFileError, match=reason):
        wcd.settle(tmp_path, [_GENERATOR], runner, 5)


@pytest.mark.parametrize("value", ["", "   ", None, 5, ["a"], {"a": 1}, "bin/venv-python 'x.py"])
def test_a_generator_value_that_is_not_a_command_is_a_reason(tmp_path: Path, value: object) -> None:
    ran: list[list[str]] = []

    def runner(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(wcd.DerivedFileError, match="is not a command"):
        wcd.settle(tmp_path, [value], runner, 5)  # type: ignore[list-item]
    assert ran == []


def test_this_repository_lists_the_generated_files_that_gated_wording_feeds() -> None:
    listed = wcd.generators(Path(__file__).resolve().parents[1])
    assert {"docs/decisions-index.json", "config/release/tier_b_decisions.yaml", _COPY} <= listed.keys()
# timing trial, never merged
