"""Mirror of scripts/checks/verification/validate_graduated_rerun_changed_files.py (fast-tier re-run by changed file)."""

import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.verification import validate_graduated_rerun_changed_files as changed_files
from scripts.checks.verification.validate_known_red_shrinks import known_red_rel
from scripts.verification_graduation import shard_path_for
from tests.fixtures.project_root import make_fixture_project

_CAP = "test $(wc -l < docs/router.yaml) -le 2"


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _record(root: Path, check_id: str, script: str, guard_target: str = "none") -> None:
    row = {
        "check_id": check_id,
        "primitive_slot": "command_exit_zero",
        "guard_target": guard_target,
        "check_spec": {"command": ["bash", "-c", script]},
    }
    path = shard_path_for(check_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(row), encoding="utf-8")


def _listed(root: Path, ids: list[str]) -> None:
    entries = [{"check_id": i, "owner_rec": "rec-1", "entered_at": "2026-11-03"} for i in ids]
    _write(root, known_red_rel(), yaml.safe_dump({"schema_version": 1, "entries": entries}))


def _commit(root: Path) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fixture project in its own git repository; its base is origin/main, as on a pull request."""
    for name in ("GITHUB_EVENT_NAME", "GITHUB_REF", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "CI", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)
    root = make_fixture_project(tmp_path)
    _git(root, "init", "-q", "-b", "work")
    _write(root, "docs/router.yaml", "a\nb\n")
    _write(root, "pkg/mod.py", "X = 1\n")
    _listed(root, [])
    return root


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    changed_files.validate_graduated_rerun_changed_files(failed, root=root)
    return failed


def test_a_record_that_names_a_changed_file_runs_in_the_fast_tier(repo: Path) -> None:
    _record(repo, "router-cap", _CAP)
    _record(repo, "other", "touch ran.sentinel; exit 1")
    _commit(repo)
    _write(repo, "docs/router.yaml", "a\nb\nc\n")
    failed = _run(repo)
    assert len(failed) == 1
    assert "router-cap" in failed[0]
    detail = registry.pop_failure_detail()
    assert detail is not None
    assert [item.split(": ", 1)[0] for item in detail] == ["router-cap"]
    assert not (repo / "ran.sentinel").exists()


@pytest.mark.parametrize(
    ("script", "target", "touched"),
    [
        ("cat ./docs/router.yaml; exit 1", "none", "docs/router.yaml"),
        ("exit 1", "docs/router.yaml", "docs/router.yaml"),
        ("echo HEAD:docs/router.yaml; exit 1", "none", "docs/router.yaml"),
        ("echo --config=docs/router.yaml; exit 1", "none", "docs/router.yaml"),
        ("echo docs/router.yaml:12; exit 1", "none", "docs/router.yaml"),
        ("echo 'from pkg.mod import X'; exit 1", "none", "pkg/mod.py"),
        ("echo pkg.mod.X; exit 1", "none", "pkg/mod.py"),
        ("echo 'import pkg'; echo pkg.sub; exit 1", "none", "pkg/sub/__init__.py"),
    ],
)
def test_the_spellings_that_name_a_file(repo: Path, script: str, target: str, touched: str) -> None:
    _commit(repo)
    _record(repo, "named", script, target)
    _write(repo, touched, "changed\n")
    assert [f for f in _run(repo) if "named" in f]


@pytest.mark.parametrize(
    "script", ["echo docs/router.yaml.bak", "echo old/docs/router.yaml", "echo docs/", "echo router.yaml"]
)
def test_a_longer_or_shorter_name_is_another_file(repo: Path, script: str) -> None:
    _record(repo, "near", f"{script}; exit 1")
    _commit(repo)
    _write(repo, "docs/router.yaml", "changed\n")
    assert _run(repo) == []


def test_a_deleted_file_runs_the_records_that_name_it(repo: Path) -> None:
    _record(repo, "needs-it", "test -f pkg/mod.py")
    _commit(repo)
    (repo / "pkg/mod.py").unlink()
    assert "needs-it" in _run(repo)[0]


def test_a_record_that_passes_when_run_alone_is_named_load_sensitive(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    flag = repo.parent / "flag"
    _record(repo, "flaky", f"cat docs/router.yaml; [ -e {flag} ] || {{ touch {flag}; exit 1; }}")
    _commit(repo)
    _write(repo, "docs/router.yaml", "changed\n")
    assert _run(repo) == []
    assert "load-sensitive (failed in the pool, passed alone): flaky" in capsys.readouterr().out


def test_a_committed_rename_runs_records_naming_either_name(repo: Path) -> None:
    _record(repo, "old-name", "test -f docs/router.yaml")
    _record(repo, "new-name", "test ! -e docs/moved.yaml")
    _commit(repo)
    _git(repo, "mv", "docs/router.yaml", "docs/moved.yaml")
    _git(repo, "commit", "-q", "-m", "rename")
    assert sorted(f.split()[2] for f in _run(repo)) == ["new-name", "old-name"]


def test_a_record_already_red_on_the_base_does_not_fail_the_change(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _record(repo, "old-red", "cat docs/router.yaml; exit 1")
    _commit(repo)
    _write(repo, "docs/router.yaml", "changed\n")
    assert _run(repo) == []
    assert "old-red is red on the base too" in capsys.readouterr().out


def test_a_listed_red_record_passes(repo: Path) -> None:
    _record(repo, "router-cap", _CAP)
    _listed(repo, ["router-cap"])
    _commit(repo)
    _write(repo, "docs/router.yaml", "a\nb\nc\n")
    assert _run(repo) == []


def test_a_file_that_many_records_name_is_left_to_main(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(changed_files, "MAX_RECORDS_PER_FILE", 2)
    for number in range(3):
        _record(repo, f"router-{number}", _CAP)
    _record(repo, "module", "grep -q 'X = 1' pkg/mod.py")
    _commit(repo)
    _write(repo, "docs/router.yaml", "a\nb\nc\n")
    _write(repo, "pkg/mod.py", "X = 2\n")
    failed = _run(repo)
    assert [f.split()[2] for f in failed] == ["module"]
    assert "left to main: 3 records name docs/router.yaml (limit 2 a file)" in capsys.readouterr().out


def test_a_slow_record_is_left_to_main(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(changed_files, "RECORD_LIMIT_S", 3)
    _record(repo, "slow", "cat docs/router.yaml; sleep 60; exit 1")
    _commit(repo)
    _write(repo, "docs/router.yaml", "changed\n")
    assert _run(repo) == []
    assert "left to main: slow timed out after 3 s" in capsys.readouterr().out


def test_records_that_cannot_start_in_time_are_left_to_main(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(changed_files, "START_WITHIN_S", -1)
    _record(repo, "late", "cat docs/router.yaml; exit 1")
    _commit(repo)
    _write(repo, "docs/router.yaml", "changed\n")
    assert _run(repo) == []
    assert "left to main: late not started in time" in capsys.readouterr().out


def test_a_record_the_base_cannot_answer_in_time_is_left_to_main(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(changed_files, "RECORD_LIMIT_S", 3)
    _record(repo, "slow-before", "grep -q b docs/router.yaml && sleep 60; exit 1")
    _commit(repo)
    _write(repo, "docs/router.yaml", "a\n")
    assert _run(repo) == []
    assert "left to main: slow-before is red here, and the base did not answer in time" in capsys.readouterr().out


def test_a_renamed_test_that_a_record_pins_fails(repo: Path) -> None:
    _write(repo, "tests/test_x.py", "def test_old() -> None: ...\n")
    _record(repo, "pin", "bin/venv-python -m pytest tests/test_x.py::test_old -q")
    _commit(repo)
    _write(repo, "tests/test_x.py", "def test_new() -> None: ...\n")
    failed = _run(repo)
    assert len(failed) == 1
    assert "pinned test id does not resolve" in failed[0]


def test_plan_files_are_left_to_the_plan_reader_check(repo: Path) -> None:
    _record(repo, "plan-reader", "cat docs/plans/PLAN-x.yaml; exit 1")
    _commit(repo)
    _write(repo, "docs/plans/PLAN-x.yaml", "slug: x\n")
    assert _run(repo) == []


def test_no_changed_file_examines_nothing(repo: Path) -> None:
    _record(repo, "router-cap", "cat docs/router.yaml; exit 1")
    _commit(repo)
    assert _run(repo) == []
    declaration = registry.pop_declaration()
    assert declaration is not None
    assert (declaration.kind, declaration.count) == ("examined", 0)


def test_an_unreadable_diff_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert "git diff failed" in _run(make_fixture_project(tmp_path))[0]


def test_no_resolvable_base_fails(repo: Path) -> None:
    _record(repo, "router-cap", _CAP)
    _commit(repo)
    _write(repo, "docs/router.yaml", "a\nb\nc\n")
    _git(repo, "commit", "-q", "-a", "-m", "change")
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert "git gave no base" in _run(repo)[0]


def test_a_base_that_git_cannot_diff_against_fails(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _commit(repo)
    monkeypatch.setattr(changed_files._common, "status_diff_base", lambda root=None: "no-such-ref")
    assert "git diff failed" in _run(repo)[0]


def test_an_unreadable_base_excuses_nothing(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _record(repo, "router-cap", _CAP)
    _commit(repo)
    _write(repo, "docs/router.yaml", "a\nb\nc\n")

    def refuse(ref: str, repo_root: Path | None = None) -> None:
        raise changed_files.GraduationError("no worktree")

    monkeypatch.setattr(changed_files, "git_worktree", refuse)
    assert "router-cap" in _run(repo)[0]
    monkeypatch.setattr(changed_files._common, "status_diff_base", lambda root=None: None)
    assert changed_files._on_base(repo, {"router-cap"}) == (set(), set())


def test_a_missing_known_red_list_fails(repo: Path) -> None:
    (repo / known_red_rel()).unlink()
    _commit(repo)
    assert "known_red.yaml" in _run(repo)[0]


def test_the_check_runs_on_every_pull_request_and_never_in_the_full_tier() -> None:
    entry = registry._ALL_ENTRIES["validate_graduated_rerun_changed_files"]
    assert (entry.pre, entry.full_segment, entry.pre_globs) == (True, None, None)
