"""Real-git tests for entries on an already-implemented plan (rec-6291, rec-5463)."""

from __future__ import annotations

from pathlib import Path

from scripts.checks.verification.validate_weakening_dispositions import _read_file, _read_file_at_ref, run_check
from tests.fixtures.weakening_dispositions_repo import (
    ASSERT_KEY,
    PLAN,
    STRONG_TEST,
    WEAK_TEST,
    commit_all,
    init_repo,
    planned_entry,
    write,
    write_plan,
)

_OTHER = "[assertion-removed] tests/t.py::test_b"


def _judge(root: Path, base: str) -> list[str]:
    from tests.fixtures.weakening_dispositions_repo import git  # noqa: PLC0415

    out = git(root, "diff", "--name-status", "--no-renames", base, "HEAD").stdout
    changed = [tuple(line.split("\t", 1)) for line in out.splitlines()]
    failed: list[str] = []
    run_check(
        failed,
        root=root,
        base=base,
        head="HEAD",
        status_changed=changed,  # type: ignore[arg-type]
        read_base=lambda p: _read_file_at_ref(root, base, p),
        read_head=lambda p: _read_file(root, p),
        in_push=False,
    )
    return failed


def _repo(tmp_path: Path, *, implemented: object, entries: list[dict] | None = None) -> tuple[Path, str]:
    root = tmp_path / "repo"
    base = init_repo(root, {"tests/t.py": STRONG_TEST})
    extra = {"implementation_declared": implemented} if implemented is not None else {}
    write_plan(root, PLAN, entries or [], **extra)
    return root, commit_all(root, "plan")


def _weaken(root: Path, entries: list[dict] | None = None, implemented: object = True) -> None:
    write(root, "tests/t.py", WEAK_TEST)
    extra = {"implementation_declared": implemented} if implemented is not None else {}
    write_plan(root, PLAN, entries if entries is not None else [planned_entry()], note="touched", **extra)


def test_a_base_entry_of_an_implemented_plan_does_not_clear_a_new_candidate(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=True, entries=[planned_entry()])
    _weaken(root)
    commit_all(root, "weaken")
    failed = _judge(root, base)
    assert any("matched only by a base entry of implemented plan" in m for m in failed)


def test_an_entry_edited_in_the_same_diff_clears_the_candidate(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=True, entries=[planned_entry()])
    _weaken(root, [planned_entry(cite="acceptance_criteria[1]")])
    commit_all(root, "weaken")
    assert _judge(root, base) == []


def test_a_base_entry_of_a_plan_not_yet_implemented_still_clears(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=None, entries=[planned_entry()])
    _weaken(root, implemented=None)
    commit_all(root, "weaken")
    assert _judge(root, base) == []


def test_a_plans_only_diff_cannot_add_an_entry_to_an_implemented_plan(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=True)
    write_plan(root, PLAN, [planned_entry()], implementation_declared=True)
    commit_all(root, "entry")
    failed = _judge(root, base)
    assert any("plans-only diff adds entry" in m for m in failed)


def test_a_plans_only_rewrite_of_a_base_key_is_allowed(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=True, entries=[planned_entry()])
    write_plan(root, PLAN, [planned_entry(cite="acceptance_criteria[1]")], implementation_declared=True)
    commit_all(root, "rewrite")
    assert _judge(root, base) == []


def test_a_plans_only_entry_in_a_new_or_unimplemented_plan_is_allowed(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=None)
    write_plan(root, PLAN, [planned_entry()])
    write_plan(root, "docs/plans/PLAN-new.yaml", [planned_entry(_OTHER)], implementation_declared=True)
    commit_all(root, "entries")
    assert _judge(root, base) == []


def test_a_plans_only_entry_naming_a_candidate_the_diff_has_is_allowed(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented=True, entries=[planned_entry(_OTHER)])
    write_plan(root, PLAN, [planned_entry(_OTHER), planned_entry(ASSERT_KEY)], implementation_declared=True)
    write(root, "tests/t.py", WEAK_TEST)
    commit_all(root, "both")
    failed = _judge(root, base)
    assert not any("plans-only" in m for m in failed)


def test_a_non_boolean_implementation_declared_counts_as_implemented(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, implemented="true", entries=[planned_entry()])
    _weaken(root)
    commit_all(root, "weaken")
    assert any("implemented plan" in m for m in _judge(root, base))
