"""Tests for scripts/checks/misc/validate_diff_coverage.py: the per-file coverage rule, held before merge."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from scripts import test_coverage_checker as checker
from scripts.checks import _common, _pytest_diff, registry
from scripts.checks.misc import validate_diff_coverage as subject
from tests.fixtures.declared_testpaths import declare_source_roots

SOURCE = "scripts/area/probe.py"
HOME = "tests/area/test_probe.py"
ABSENT = "surely_absent_package"
REAL_DIFF = _common.get_status_aware_diff
REAL_READABLE = subject._change_is_readable
COVERED = (
    "from scripts.area.probe import pick\n\n\ndef test_pick():\n    assert pick(True) == 1\n    assert pick(False) == 2\n"
)
HALF = "from scripts.area.probe import pick\n\n\ndef test_pick():\n    assert pick(True) == 1\n"


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small repository whose one changed file is SOURCE; each test writes HOME."""
    declare_source_roots(tmp_path)
    for folder in ("scripts", "scripts/area"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / SOURCE).write_text("def pick(first):\n    if first:\n        return 1\n    return 2\n", encoding="utf-8")
    (tmp_path / HOME).parent.mkdir(parents=True)
    for module in (_common, checker):
        monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(_common, "get_status_aware_diff", lambda root=None: [("M", SOURCE), ("D", "scripts/area/gone.py")])
    monkeypatch.setattr(subject, "_change_is_readable", lambda: True)
    monkeypatch.setattr(checker, "map_source_to_test", lambda source, **_: tmp_path / HOME)
    monkeypatch.setattr(_pytest_diff, "_excluded_heavy_import_names", lambda: {ABSENT, "json"})
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.delenv("_COVERAGE_SUBPROCESS", raising=False)
    monkeypatch.setattr(registry, "failure_detail", lambda _: None)
    monkeypatch.setattr(registry, "examined", lambda *_, **__: None)
    monkeypatch.setattr(registry, "skipped", lambda _: None)
    return tmp_path


def _commit(tree: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make the tree a repository with one commit, read by the real git calls."""
    monkeypatch.setattr(_common, "get_status_aware_diff", REAL_DIFF)
    monkeypatch.setattr(subject, "_change_is_readable", REAL_READABLE)
    monkeypatch.setattr(_common, "push_context_base", lambda root=None: None)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run([*git, *args], cwd=tree, check=True)
    return git


def _judge(tree: Path, home: str) -> list[str]:
    (tree / HOME).write_text(home, encoding="utf-8")
    subject.measure_changed_files(tests_failed=False)
    failed: list[str] = []
    subject.validate_diff_coverage(failed)
    return failed


def test_uncovered_added_line_fails_the_fast_tier(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _judge(tree, HALF) == ["Coverage below 100%"]
    assert f"  - {SOURCE}: 75.0% line coverage (expected 100%)" in capsys.readouterr().out


def test_a_gap_older_than_the_change_fails_although_every_added_line_is_covered(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = _commit(tree, monkeypatch)
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=tree, check=True)
    assert _judge(tree, HALF) == []
    changed = (tree / SOURCE).read_text(encoding="utf-8").replace("return 1", "return 2 - 1")
    (tree / SOURCE).write_text(changed, encoding="utf-8")
    assert _judge(tree, HALF) == ["Coverage below 100%"]


def test_a_covered_file_passes_and_its_result_is_read_once(tree: Path) -> None:
    assert _judge(tree, COVERED) == []
    assert not (tree / subject.RESULT_REL).exists()
    failed: list[str] = []
    subject.validate_diff_coverage(failed)
    assert failed == ["Coverage of the changed files (not measured)"]


@pytest.mark.parametrize("base", [None, "0" * 40], ids=["git gives no base", "git diff fails"])
def test_a_change_that_git_cannot_read_fails(
    tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], base: str | None
) -> None:
    _commit(tree, monkeypatch)
    if base is not None:
        monkeypatch.setattr(_common, "status_diff_base", lambda root=None: base)
    assert _judge(tree, COVERED) == ["Coverage below 100%"]
    assert f"  - {subject.UNREADABLE}" in capsys.readouterr().out


@pytest.mark.parametrize("text", ['{"skipped": nu', '{"skipped": null, "files": 1, "left_to_full_tier": {}}', "[]"])
def test_a_result_of_another_shape_fails(tree: Path, text: str) -> None:
    path = tree / subject.RESULT_REL
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    failed: list[str] = []
    subject.validate_diff_coverage(failed)
    assert failed == ["Coverage of the changed files (not measured)"]


@pytest.mark.parametrize(
    "needs",
    [
        f"import pytest\n\n\ndef test_other():\n    pytest.importorskip('{ABSENT}', reason='{ABSENT} is not installed')\n",
        f"\n\ndef test_other():\n    import {ABSENT}\n",
        f"import pytest\n\npytest.importorskip('{ABSENT}')\n",
    ],
    ids=["a test skips", "a test fails", "the whole file skips"],
)
def test_a_file_whose_tests_need_a_left_out_package_is_left_to_the_full_tier(
    tree: Path, capsys: pytest.CaptureFixture[str], needs: str
) -> None:
    assert _judge(tree, needs if "\n\npytest." in needs else HALF + needs) == []
    assert f"left to the full tier: {SOURCE}, whose own tests need '{ABSENT}'" in capsys.readouterr().out


@pytest.mark.parametrize("names", [set(), {"json"}], ids=["nothing is left out", "the left-out package is installed"])
def test_no_package_is_named_when_none_is_absent(tree: Path, monkeypatch: pytest.MonkeyPatch, names: set[str]) -> None:
    monkeypatch.setattr(_pytest_diff, "_excluded_heavy_import_names", lambda: names)
    assert _judge(tree, HALF + f"    import {ABSENT}\n") == ["Coverage below 100%"]


def test_one_file_of_a_test_folder_excuses_the_source_file_by_name(
    tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(checker, "map_source_to_test", lambda source, **_: (tree / HOME).parent)
    (tree / HOME).with_name("test_sibling.py").write_text(
        f"import pytest\n\npytest.importorskip('{ABSENT}', reason='env: {ABSENT} is not installed')\n", encoding="utf-8"
    )
    assert _judge(tree, HALF) == []
    assert f"left to the full tier: {SOURCE}, whose own tests need '{ABSENT}'" in capsys.readouterr().out


@pytest.mark.parametrize("reason", ["not today", f"the {ABSENT} report comes later"], ids=["no package", "named in passing"])
def test_a_skip_for_another_reason_does_not_excuse_a_shortfall(tree: Path, reason: str) -> None:
    skip = f"\n\nimport pytest\n\n\ndef test_other():\n    pytest.skip('{reason}')\n"
    assert _judge(tree, HALF + skip) == ["Coverage below 100%"]


def test_a_test_file_that_cannot_be_imported_fails(tree: Path) -> None:
    assert _judge(tree, "from scripts.area.probe import no_such_name\n") == ["Coverage below 100%"]


def test_a_measurement_that_leaves_no_report_fails(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class NoReport(subprocess.Popen):
        def __init__(self, command: list[str], **kwargs: object) -> None:
            super().__init__([command[0], "-c", "raise SystemExit(3)"], **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "Popen", NoReport)
    assert _judge(tree, COVERED) == ["Coverage below 100%"]


@pytest.mark.parametrize("added", [[], ["Tests (pytest)"]])
def test_the_measurement_comes_after_the_block_and_hears_of_its_failures(
    monkeypatch: pytest.MonkeyPatch, added: list[str]
) -> None:
    calls: list[object] = []
    monkeypatch.setattr(subject, "measure_changed_files", lambda *, tests_failed: calls.append(tests_failed))
    failed = ["an earlier failure"]
    with subject.measuring_changed_files(failed):
        calls.append("tests")
        failed.extend(added)
    assert calls == ["tests", bool(added)]


def test_a_changed_file_with_no_test_file_fails(tree: Path) -> None:
    subject.measure_changed_files(tests_failed=False)
    result = json.loads((tree / subject.RESULT_REL).read_text(encoding="utf-8"))
    assert result["short"] == [f"{SOURCE}: missing test file: {HOME}"]


def test_a_measurement_that_stops_leaves_no_older_result(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subject.measure_changed_files(tests_failed=True)
    monkeypatch.setattr(checker, "check_test_file_exists", lambda _: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        subject.measure_changed_files(tests_failed=False)
    failed: list[str] = []
    subject.validate_diff_coverage(failed)
    assert failed == ["Coverage of the changed files (not measured)"]


def test_no_changed_source_file_passes(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_common, "get_status_aware_diff", lambda root=None: [("M", "docs/a.md")])
    assert _judge(tree, HALF) == []


def _nested(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    monkeypatch.setenv("_COVERAGE_SUBPROCESS", "1")
    return {"tests_failed": False}


@pytest.mark.parametrize(
    ("arrange", "reason"), [(lambda _: {"tests_failed": True}, subject.TESTS_FAILED), (_nested, subject.NESTED)]
)
def test_nothing_is_measured_after_a_failed_test_or_inside_a_measurement(
    tree: Path, monkeypatch: pytest.MonkeyPatch, arrange: Callable[[pytest.MonkeyPatch], dict[str, bool]], reason: str
) -> None:
    skips: list[str] = []
    monkeypatch.setattr(registry, "skipped", skips.append)
    monkeypatch.setattr(checker, "check_per_file_coverage", lambda _: pytest.fail("measured"))
    subject.measure_changed_files(**arrange(monkeypatch))
    failed: list[str] = []
    subject.validate_diff_coverage(failed)
    assert (failed, skips) == ([], [reason])
