"""Mirror test for validate_shipped_decision_citations (rec-6735): synthetic two-commit repositories under tmp_path."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.checks import registry
from scripts.checks.contracts import release_table
from scripts.checks.decisions import validate_shipped_decision_citations as check

SHIPS = "scripts/tool.py"
OLD = 'print("kept (Decision 84)")\n'
TABLE = """\
directories: {scripts/: core_engine, hooks/: optional_profile, tests/: {repository_only: dev_environment, why: "w"}}
files:
  scripts/half.py: {split: [core_engine, repository_only], rec: rec-1}
  scripts/maybe.py: {candidate: core_engine, rec: rec-1}
  docs/contracts/ships.yaml: release_schema_defaults
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _write(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        target = root / rel
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _judge(tmp_path: Path, base: dict[str, str | None], head: dict[str, str | None]) -> list[str]:
    _git(tmp_path, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(tmp_path, "config", key, value)
    _write(tmp_path, {"docs/contracts/release-classification.yaml": TABLE, **base})
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(tmp_path, "checkout", "-q", "-b", "feature")
    _write(tmp_path, head)
    failed: list[str] = []
    registry.pop_declaration()
    check.validate_shipped_decision_citations(failed, root=tmp_path)
    return failed


@pytest.fixture(autouse=True)
def _no_push_context(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("path", "line", "remedy"),
    [
        (SHIPS, 'print(f"no {1} (Decision 55 cl.2)")\n', "'Decision 55 cl.2' -> 'otl-055#c2'"),
        (SHIPS, 'ID = "dec-055"\n', "'dec-055' -> 'otl-055'"),
        (SHIPS, 'print("see decision 55")\n', "'decision 55' has no otl form, reword it"),
        ("hooks/run.sh", 'echo "refused (Decision 55)"\n', "'Decision 55' -> 'otl-055'"),
        ("scripts/notes.md", "# Rules (Decision 55)\n", "'Decision 55' -> 'otl-055'"),
        ("scripts/NOTES.MD", "# Rules (Decision 55)\n", "'Decision 55' -> 'otl-055'"),
        ("scripts/notes.md.j2", "# Rules (Decision 55)\n", "'Decision 55' -> 'otl-055'"),
        (SHIPS, 'B = b"Decision 55"\n', "'Decision 55' -> 'otl-055'"),
        ("scripts/conf.yaml", "why: refused (Decision 55)\n", "'Decision 55' -> 'otl-055'"),
        ("scripts/TOOL2.PY", 'print("Decision 55")\n', "'Decision 55' -> 'otl-055'"),
    ],
)
def test_new_dec_citation_in_a_shipping_file_fails(tmp_path: Path, path: str, line: str, remedy: str) -> None:
    before = OLD if path.lower().endswith(".py") else "echo 1\n"
    failed = _judge(tmp_path, {path: before}, {path: before + line})
    assert len(failed) == 1
    assert f"{path}:2 {remedy}" in failed[0]
    assert "'Decision 84'" not in failed[0]


@pytest.mark.parametrize(
    "head",
    [
        {SHIPS: OLD + '# why: Decision 55\ndef f():\n    """Decision 55."""\n'},
        {SHIPS: OLD + 'print("refused (otl-055#c2)")\n'},
        {SHIPS: None, "scripts/moved.py": OLD},
        {SHIPS: 'print("kept, reworded (Decision 84)")\n'},
        {SHIPS: 'print("kept (otl-084)")\n', "scripts/new.py": 'print("Decision 55")\n'},
        {"hooks/run.sh": "#!/bin/sh\necho 1  # Decision 55\n"},
        {"tests/test_x.py": 'X = "Decision 55"\n', "scripts/half.py": 'X = "Decision 55"\n'},
        {"scripts/maybe.py": 'X = "Decision 55"\n', "docs/contracts/ships.yaml": "why: Decision 55\n"},
    ],
    ids=["comments", "otl", "moved", "touched", "net zero", "shell comment", "never ships", "judged elsewhere"],
)
def test_what_a_diff_may_do(tmp_path: Path, head: dict[str, str | None]) -> None:
    assert _judge(tmp_path, {SHIPS: OLD}, head) == []


@pytest.mark.parametrize(
    ("path", "added", "line"),
    [
        ("scripts/notes.md", "see Decision\n84\n\nand decision 43\n", 5),
        (SHIPS, 'TEXT = """\nfirst\nsee decision 43\n"""\n', 4),
    ],
    ids=["document", "multi-line string"],
)
def test_an_unread_spelling_is_named_on_its_own_line(tmp_path: Path, path: str, added: str, line: int) -> None:
    before = "x = 1\n"
    failed = _judge(tmp_path, {path: before}, {path: before + added})
    assert len(failed) == 1 and f"{path}:{line} 'decision 43' has no otl form" in failed[0]


def test_a_byte_order_mark_does_not_stop_the_reading(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {SHIPS: "\ufeff" + OLD}, {SHIPS: "\ufeff" + OLD + 'ID = "dec-055"\n'})
    assert len(failed) == 1 and f"{SHIPS}:2 'dec-055'" in failed[0]


def test_a_file_that_does_not_parse_fails(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {SHIPS: OLD}, {SHIPS: "def f(:\n"})
    assert len(failed) == 1 and f"{SHIPS} does not parse" in failed[0]


def test_an_unreadable_file_fails_by_name(tmp_path: Path) -> None:
    _judge(tmp_path, {SHIPS: OLD}, {SHIPS: OLD + 'ID = "dec-055"\n'})
    (tmp_path / "scripts/link.py").symlink_to(".")
    failed: list[str] = []
    registry.pop_declaration()
    check.validate_shipped_decision_citations(failed, root=tmp_path)
    assert len(failed) == 2
    assert "scripts/link.py cannot be read: " in failed[0] and f"{SHIPS}:2 'dec-055'" in failed[1]


def test_a_repair_of_a_file_that_did_not_parse_passes(tmp_path: Path) -> None:
    assert _judge(tmp_path, {SHIPS: "def f(:\n"}, {SHIPS: "print(1)\n"}) == []


def test_a_base_that_does_not_parse_leaves_its_citations_new_and_is_named(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {SHIPS: "def f(:\n"}, {SHIPS: OLD})
    assert len(failed) == 1 and f"the base of {SHIPS} does not parse" in failed[0] and f"{SHIPS}:1" in failed[0]


def test_text_moved_in_from_a_file_that_never_ships_counts_as_new(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {"tests/test_x.py": OLD}, {"tests/test_x.py": None, "scripts/in.py": OLD})
    assert len(failed) == 1 and "scripts/in.py:1" in failed[0]


def test_a_release_table_that_does_not_load_fails(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {SHIPS: OLD}, {"docs/contracts/release-classification.yaml": "files: [\n"})
    assert len(failed) == 1 and "the release table does not load" in failed[0]


def test_a_lost_rows_file_fails_by_name(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {SHIPS: OLD}, {release_table.CONTRACT_REL: "pins: {}\n"})
    assert len(failed) == 1 and f"does not load: {tmp_path / release_table.CONTRACT_REL}" in failed[0]
    assert release_table.ROWS_REL in failed[0]


def test_a_base_that_git_cannot_resolve_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(root: Path | None = None) -> str:
        raise RuntimeError("shallow")

    monkeypatch.setattr(check._common, "status_diff_base", _raise)
    failed: list[str] = []
    registry.pop_declaration()
    check.validate_shipped_decision_citations(failed, root=tmp_path)
    declared = registry.pop_declaration()
    assert failed == ["shipped decision citations: no usable base: shallow"] and declared is not None


def test_no_base_is_a_skip_and_never_a_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check._common, "status_diff_base", lambda root=None: None)
    failed: list[str] = []
    registry.pop_declaration()
    check.validate_shipped_decision_citations(failed, root=tmp_path)
    declared = registry.pop_declaration()
    assert failed == [] and declared is not None and declared.kind == "skipped"


def test_a_new_file_with_no_base_text_fails(tmp_path: Path) -> None:
    failed = _judge(tmp_path, {"tests/test_x.py": "X = 1\n"}, {"scripts/new.py": OLD})
    assert len(failed) == 1 and "from 0 to 1" in failed[0]


def test_the_batch_reader_leaves_out_what_the_base_does_not_hold(tmp_path: Path) -> None:
    _judge(tmp_path, {SHIPS: OLD}, {})
    assert check._base_texts(tmp_path, "HEAD", ["scripts/none.py", SHIPS]) == {SHIPS: OLD}


def test_git_failing_to_show_the_base_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = check._common.run

    def _run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if cmd[1] == "cat-file" and "--batch" in cmd:
            return subprocess.CompletedProcess(cmd, 1, b"", b"broken pack")
        return real(cmd, **kwargs)

    monkeypatch.setattr(check._common, "run", _run)
    failed = _judge(tmp_path, {SHIPS: OLD}, {SHIPS: OLD + 'ID = "dec-055"\n'})
    assert failed == ["shipped decision citations: git cat-file failed: broken pack"]


def test_a_base_text_git_does_not_hold_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check, "_base_texts", lambda tree, base, paths: {})
    failed = _judge(tmp_path, {SHIPS: OLD}, {SHIPS: OLD + 'ID = "dec-055"\n'})
    assert any(f"{SHIPS} cannot be read" in item for item in failed)


def test_it_runs_on_every_diff_in_both_tiers() -> None:
    entry = registry._ALL_ENTRIES["validate_shipped_decision_citations"]
    assert entry.pre is True and entry.pre_globs is None and entry.full_segment == "full_after_lint"


def test_the_check_itself_does_not_ship() -> None:
    row = release_table.load().resolve("scripts/checks/decisions/validate_shipped_decision_citations.py")
    assert row is not None and (row.kind, row.bucket) == ("bucket", release_table.REASONED)
