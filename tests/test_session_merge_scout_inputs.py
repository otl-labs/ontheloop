"""The merge gate's scout-input predicate (rec-5654, Decision 288): a plan whose scout inputs main moved is refused."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.roadmap import _plan_rescout_barrier, _plan_rescout_wiring
from scripts.paths import role_rel, role_table
from scripts.paths.roles import ROLES_REL
from scripts.roadmap import plan_fingerprint
from scripts.session import merge_scout_inputs as msi
from tests.fixtures import merge_overlap_repos as fx
from tests.fixtures.merge_overlap_repos import REAL_ROOT, git
from tests.fixtures.project_root import project_file_rel

PLAN = "docs/plans/PLAN-demo.yaml"
SIDECAR = "docs/plans/approved/demo.yaml"
_RECORDING = {"on": False, "opened": set()}


def _audit(event: str, args: tuple) -> None:
    if _RECORDING["on"] and event == "open" and args and isinstance(args[0], str):
        _RECORDING["opened"].add(args[0])


sys.addaudithook(_audit)


def _judge(repo: Path, **kwargs: object) -> msi.Verdict:
    return msi.judge(repo, "pr", "main", fx.scout_merge_base(repo), **kwargs)  # type: ignore[arg-type]


def _decisions(repo: Path, old: str, new: str) -> None:
    path = repo / "docs/DECISIONS.md"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def _main_moves(repo: Path, old: str = "body one", new: str = "body 1") -> None:
    fx.scout_on_main(repo)
    _decisions(repo, old, new)
    fx.scout_commit(repo, "main moves a decision")
    git(repo, "checkout", "-q", "pr")


def _plan_pr(tmp_path: Path, **overrides: object) -> Path:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, PLAN, fx.scout_plan_text(**overrides))
    fx.scout_commit(repo, "add plan")
    return repo


def test_plan_pr_is_refused_when_main_moved_a_cited_decision(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    verdict = _judge(repo)
    assert verdict.kind == msi.STALE and verdict.path == "computed" and verdict.plans == ("PLAN-demo.yaml",)


def test_plan_pr_is_clear_when_main_moved_an_uncited_decision(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo, "body two", "body 2")
    verdict = _judge(repo)
    assert verdict.kind == msi.CLEAR and verdict.path == "computed" and verdict.candidates == 1


def test_code_pr_is_clear_when_main_moved_a_cited_decision(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, "src/b.py", "y = 2\n")
    fx.scout_commit(repo, "code")
    _main_moves(repo)
    verdict = _judge(repo, timeout=0.0)
    assert (verdict.kind, verdict.path) == (msi.CLEAR, "no-plan")


def test_build_pr_with_unchanged_plan_inputs_is_clear(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "plan on main")
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, PLAN, fx.scout_plan_text(context=["bookkeeping edit"]))
    fx.scout_commit(repo, "build edits the plan")
    _main_moves(repo)
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path, verdict.candidates) == (msi.CLEAR, "computed", 1)


def test_sidecar_only_change_is_not_a_candidate(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, SIDECAR, "schema_version: 1\n")
    fx.scout_commit(repo, "sidecar only")
    _main_moves(repo)
    assert (_judge(repo).kind, _judge(repo).path) == (msi.CLEAR, "no-plan")


def test_plan_below_schema_six_is_not_a_candidate(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path, schema_version=5)
    _main_moves(repo)
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path, verdict.candidates) == (msi.CLEAR, "no-candidate", 0)


def test_deleted_plan_is_skipped(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "plan on main")
    fx.scout_pr_branch(repo)
    git(repo, "rm", "-q", PLAN)
    fx.scout_commit(repo, "delete")
    _main_moves(repo)
    assert _judge(repo).path == "no-plan"


def test_type_changed_plan_is_skipped(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "plan on main")
    fx.scout_pr_branch(repo)
    (repo / PLAN).unlink()
    (repo / PLAN).symlink_to("../../src/a.py")
    fx.scout_commit(repo, "type change")
    _main_moves(repo)
    assert _judge(repo).path == "no-plan"


def test_quoted_plan_path_is_skipped(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, "docs/plans/PLAN-café.yaml", fx.scout_plan_text(slug="cafe"))
    fx.scout_commit(repo, "non-ascii plan")
    _main_moves(repo)
    assert _judge(repo).path == "no-plan"


def test_candidates_equal_the_barrier_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = fx.scout_make_repo(tmp_path)
    for name in ("m", "d", "t"):
        fx.scout_write(repo, f"docs/plans/PLAN-{name}.yaml", fx.scout_plan_text(slug=name))
    fx.scout_commit(repo, "plans on main")
    git(repo, "update-ref", "refs/remotes/origin/main", "main")
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, "docs/plans/PLAN-m.yaml", fx.scout_plan_text(slug="m", context=["x"]))
    fx.scout_write(repo, "docs/plans/PLAN-a.yaml", fx.scout_plan_text(slug="a"))
    fx.scout_write(repo, "docs/plans/PLAN-café.yaml", fx.scout_plan_text(slug="cafe"))
    git(repo, "rm", "-q", "docs/plans/PLAN-d.yaml")
    (repo / "docs/plans/PLAN-t.yaml").unlink()
    (repo / "docs/plans/PLAN-t.yaml").symlink_to("../../src/a.py")
    fx.scout_commit(repo, "mixed")
    for var in ("GITHUB_EVENT_NAME", "GITHUB_BASE_REF", "GITHUB_EVENT_BEFORE"):
        monkeypatch.delenv(var, raising=False)
    barrier = {
        (s, p) for s, p in _common.get_status_aware_diff(repo) if s in ("A", "M", "??") and _common.PLAN_PATH_RE.match(p)
    }
    mine = {(s, p) for s, p in msi._plan_candidates(repo, fx.scout_merge_base(repo), "pr", ["docs/plans/"])}
    assert mine == barrier == {("M", "docs/plans/PLAN-m.yaml"), ("A", "docs/plans/PLAN-a.yaml")}
    assert callable(_plan_rescout_wiring.run)


def test_non_plan_content_at_a_plan_path_clears_when_main_is_unchanged(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, "docs/plans/PLAN-x.yaml", "not: [a plan\n")
    fx.scout_commit(repo, "not a plan")
    fx.scout_on_main(repo)
    fx.scout_write(repo, "src/other.py", "z = 1\n")
    fx.scout_commit(repo, "main moves code only")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path) == (msi.CLEAR, "main-unchanged")


def test_branch_updated_with_main_is_clear(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    git(repo, "merge", "-q", "--no-edit", "main")
    verdict = msi.judge(repo, "pr", "main", git(repo, "merge-base", "main", "pr"))
    assert (verdict.kind, verdict.path) == (msi.CLEAR, "main-unchanged")


def test_scout_input_changed_on_both_sides_is_judged_merged(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    _decisions(repo, "body two", "body 2")
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "pr edits an uncited decision and adds a plan")
    _main_moves(repo)
    verdict = _judge(repo)
    assert verdict.kind == msi.STALE and "decisions" in verdict.reason


def test_conflicting_scout_input_is_unavailable(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    _decisions(repo, "body one", "body PR")
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "pr")
    _main_moves(repo)
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "rebase_resolve" in verdict.reason and "docs/DECISIONS.md" in verdict.reason


def test_conflict_elsewhere_is_ignored(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, "src/a.py", "x = 'pr'\n")
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "pr")
    fx.scout_on_main(repo)
    fx.scout_write(repo, "src/a.py", "x = 'main'\n")
    _decisions(repo, "body one", "body 1")
    fx.scout_commit(repo, "main")
    git(repo, "checkout", "-q", "pr")
    assert _judge(repo).kind == msi.STALE


def test_unparsable_plan_is_unavailable(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, PLAN, "not: [a plan\n")
    fx.scout_commit(repo, "bad plan")
    _main_moves(repo)
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "PLAN-demo.yaml" in verdict.reason


def test_import_error_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)

    def boom(*args: object) -> None:
        raise ImportError("no plan_fingerprint")

    monkeypatch.setattr(msi, "_compare", boom)
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "ImportError" in verdict.reason


def test_unexpected_exception_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    monkeypatch.setattr(msi, "_compare", lambda *a: (_ for _ in ()).throw(RuntimeError("odd")))
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "RuntimeError: odd" in verdict.reason


def test_timeout_is_unavailable(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    verdict = _judge(repo, timeout=0.0)
    assert verdict.kind == msi.UNAVAILABLE and "deadline" in verdict.reason


@pytest.mark.parametrize("code", [2, 129])
def test_merge_tree_failure_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    real = msi._git

    def stub(root: Path, *args: str, **kw: object) -> subprocess.CompletedProcess[bytes]:
        if args and args[0] == "merge-tree":
            return subprocess.CompletedProcess(args, code, b"", b"usage: git merge-tree")
        return real(root, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(msi, "_git", stub)
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "merge-tree" in verdict.reason


def test_refusal_names_the_plan_and_the_moved_key(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    verdict = _judge(repo)
    assert "PLAN-demo.yaml" in verdict.reason and "decisions" in verdict.reason
    assert "PLAN-demo.yaml" in msi.format_line(verdict)


def test_tree_files_suffice_for_the_fingerprint() -> None:
    # The role table is release config read once per process, not a scout tree input; load it first so the
    # recorded set does not depend on which test ran before this one (rec-6140).
    role_table()
    _RECORDING["opened"].clear()
    _RECORDING["on"] = True
    try:
        plan_fingerprint.load_tree(REAL_ROOT)
    finally:
        _RECORDING["on"] = False
    seen = set()
    for opened in _RECORDING["opened"]:
        if opened.endswith((".py", ".pyc")):
            continue
        try:
            seen.add(Path(opened).resolve().relative_to(REAL_ROOT).as_posix())
        except ValueError:
            continue
    assert seen == set(plan_fingerprint.tree_files())


def test_plan_path_rule_equals_the_barrier() -> None:
    assert msi.plan_path_re(role_rel("plans")).pattern == _common.PLAN_PATH_RE.pattern


def test_schema_floor_equals_the_barrier() -> None:
    assert msi.FINGERPRINT_MIN_SCHEMA_VERSION == _plan_rescout_barrier.FINGERPRINT_MIN_SCHEMA_VERSION


def _sidecar_text(after: str) -> str:
    block = {"id": "b1", "file": "docs/DECISIONS.md", "before": "body one", "after": after}
    return yaml.safe_dump({"schema_version": 1, "slug": "demo", "blocks": [block]})


def test_main_changing_only_a_candidate_sidecar_is_computed(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_write(repo, SIDECAR, _sidecar_text("body 1"))
    fx.scout_commit(repo, "plan and sidecar on main")
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, PLAN, fx.scout_plan_text(intent="Build the other thing"))
    fx.scout_commit(repo, "pr edits the plan")
    fx.scout_on_main(repo)
    fx.scout_write(repo, SIDECAR, _sidecar_text("body 2"))
    fx.scout_commit(repo, "main edits the sidecar")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert verdict.kind == msi.STALE and "approved_blocks" in verdict.reason


def test_main_changing_an_unrelated_plan_takes_the_inputs_unchanged_path(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    fx.scout_on_main(repo)
    fx.scout_write(repo, "docs/plans/PLAN-other.yaml", fx.scout_plan_text(slug="other"))
    fx.scout_commit(repo, "main adds an unrelated plan")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path) == (msi.CLEAR, "inputs-unchanged")


def test_quoted_schema_version_is_a_candidate(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path, schema_version="7")
    _main_moves(repo)
    assert _judge(repo).kind == msi.STALE


@pytest.mark.parametrize("version", ["x", None, True])
def test_absent_or_non_integral_schema_version_is_unavailable(tmp_path: Path, version: object) -> None:
    repo = _plan_pr(tmp_path, schema_version=version)
    _main_moves(repo)
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "PLAN-demo.yaml" in verdict.reason


def test_cli_prints_the_path_taken(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    code = msi.main(["--head-ref", "pr", "--base-ref", "main", "--root", str(repo)])
    out = capsys.readouterr().out
    assert code == 1 and "path=computed" in out and "candidates=1" in out and "elapsed=" in out


def test_cli_unresolved_merge_base_is_unavailable(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = fx.scout_make_repo(tmp_path)
    assert msi.main(["--head-ref", "nope", "--base-ref", "main", "--root", str(repo)]) == 2
    assert "UNAVAILABLE" in capsys.readouterr().out


def _cp(code: int, out: bytes = b"", err: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess([], code, out, err)


def _stub_git(monkeypatch: pytest.MonkeyPatch, results: dict[str, subprocess.CompletedProcess[bytes]]) -> None:
    monkeypatch.setattr(msi, "_git", lambda root, *args, **kw: results[args[0]])


@pytest.mark.parametrize("exc", [subprocess.TimeoutExpired("git", 1), OSError("no git")])
def test_git_failure_to_run_is_unavailable(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    def boom(*a: object, **k: object) -> None:
        raise exc

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(msi._Unavailable):
        msi._git(Path("."), "status", dl=msi._Deadline(5.0))


def test_show_reads_absent_failed_and_present_files(monkeypatch: pytest.MonkeyPatch) -> None:
    dl = msi._Deadline(5.0)
    _stub_git(monkeypatch, {"ls-tree": _cp(1, err=b"bad rev")})
    with pytest.raises(msi._Unavailable, match="ls-tree"):
        msi._show(Path("."), "r", "a.txt", dl, "s")
    _stub_git(monkeypatch, {"ls-tree": _cp(0, b"other\0")})
    assert msi._show(Path("."), "r", "a.txt", dl, "s") is None
    _stub_git(monkeypatch, {"ls-tree": _cp(0, b"a.txt\0"), "show": _cp(128, err=b"gone")})
    with pytest.raises(msi._Unavailable, match="git show"):
        msi._show(Path("."), "r", "a.txt", dl, "s")
    _stub_git(monkeypatch, {"ls-tree": _cp(0, b"a.txt\0"), "show": _cp(0, b"data")})
    assert msi._show(Path("."), "r", "a.txt", dl, "s") == b"data"


def test_git_diff_failures_and_junk_lines_are_handled(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_git(monkeypatch, {"diff": _cp(2, err=b"bad")})
    with pytest.raises(msi._Unavailable, match="git diff"):
        msi._quiet_diff(Path("."), "m", "main", ["x"], None)
    with pytest.raises(msi._Unavailable, match="git diff"):
        msi._plan_candidates(Path("."), "m", "pr", ["docs/plans/"])
    listing = b"junk\nA\tdocs/plans/PLAN-a.yaml\nD\tdocs/plans/PLAN-b.yaml\n"
    _stub_git(monkeypatch, {"diff": _cp(0, listing)})
    assert msi._plan_candidates(Path("."), "m", "pr", ["docs/plans/"]) == [("A", "docs/plans/PLAN-a.yaml")]


def test_unusable_plan_documents_are_unavailable() -> None:
    with pytest.raises(msi._Unavailable, match="not a mapping"):
        msi._load_plan(b"- a\n", "PLAN-x.yaml")
    with pytest.raises(msi._Unavailable, match="slug"):
        msi._sidecar_rel({"slug": "../x"}, "PLAN-x.yaml")
    with pytest.raises(msi._Unavailable, match="absent from the PR head"):
        msi._must(None, "PLAN-x.yaml")


def test_unusable_merge_tree_output_and_missing_merged_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub_git(monkeypatch, {"merge-tree": _cp(0, b"not-a-tree\0")})
    with pytest.raises(msi._Unavailable, match="no tree id"):
        msi._conflicts(Path("."), "m", "pr", "main", msi._Deadline(5.0))
    with pytest.raises(msi._Unavailable, match="absent from the compared tree"):
        msi._read_tree_plan(tmp_path, PLAN, "PLAN-demo.yaml")


def test_modified_plan_absent_at_the_merge_base_is_not_unchanged(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    assert (
        msi._unchanged_plan(repo, fx.scout_merge_base_of(repo), PLAN, "PLAN-demo.yaml", None, None, "x", msi._Deadline(5.0))
        is False
    )


def _moved_table(old: str = " docs/plans/,", new: str = " docs/plans2/,") -> str:
    text = (REAL_ROOT / ROLES_REL).read_text(encoding="utf-8")
    assert text.count(old) == 1
    return text.replace(old, new)


def test_root_without_settings_is_unavailable(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    (repo / project_file_rel()).unlink()
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "ProjectRootNotFound" in verdict.reason


def test_judge_resolves_the_root_not_the_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _plan_pr(tmp_path)
    _main_moves(repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    assert _judge(repo).kind == msi.STALE


def _move(repo: Path, old: str, new: str) -> None:
    """Move a role's file or directory on the current branch, its row in the role table included."""
    fx.scout_write(repo, ROLES_REL, _moved_table(f" {old},", f" {new},"))
    git(repo, "mv", old.rstrip("/"), new.rstrip("/"))


def _set_table(repo: Path, table: str) -> None:
    if table == "absent":
        git(repo, "rm", "-q", ROLES_REL)
    else:
        fx.scout_write(repo, ROLES_REL, "roles: [")


MOVED_DECISIONS = ("docs/DECISIONS.md", "docs/DECISIONS2.md")


@pytest.mark.parametrize(("old", "new", "kind"), [("body one", "body 1", "STALE"), ("body two", "body 2", "CLEAR")])
def test_a_pr_that_moves_decisions_is_still_judged_against_main(tmp_path: Path, old: str, new: str, kind: str) -> None:
    repo = _plan_pr(tmp_path)
    _move(repo, *MOVED_DECISIONS)
    fx.scout_commit(repo, "the PR moves decisions")
    _main_moves(repo, old, new)
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path) == (kind, "computed"), verdict.reason


@pytest.mark.parametrize("edit", [False, True])
def test_main_moving_decisions_is_judged_by_content(tmp_path: Path, edit: bool) -> None:
    repo = _plan_pr(tmp_path)
    fx.scout_on_main(repo)
    if edit:
        _decisions(repo, "body one", "body 1")
    _move(repo, *MOVED_DECISIONS)
    fx.scout_commit(repo, "main moves decisions")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path) == (msi.STALE if edit else msi.CLEAR, "computed"), verdict.reason


@pytest.mark.parametrize("table", ["absent", "unparseable"])
def test_a_code_pr_never_reads_the_base_table(tmp_path: Path, table: str) -> None:
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, "src/b.py", "y = 2\n")
    _move(repo, *MOVED_DECISIONS)
    fx.scout_commit(repo, "code")
    fx.scout_on_main(repo)
    _set_table(repo, table)
    fx.scout_commit(repo, "main breaks the table")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path) == (msi.CLEAR, "no-plan")


@pytest.mark.parametrize("plan_pr", [True, False])
def test_a_repository_that_tracks_no_role_table_is_judged_in_the_running_layout(tmp_path: Path, plan_pr: bool) -> None:
    repo = fx.scout_make_repo(tmp_path)
    git(repo, "rm", "-q", ROLES_REL)
    fx.scout_commit(repo, "no table anywhere")
    fx.scout_pr_branch(repo)
    fx.scout_write(repo, PLAN if plan_pr else "src/b.py", fx.scout_plan_text() if plan_pr else "y = 2\n")
    fx.scout_commit(repo, "change")
    _main_moves(repo)
    assert _judge(repo).kind == (msi.STALE if plan_pr else msi.CLEAR)


def test_a_ref_older_than_the_role_table_is_not_assumed_quiet(tmp_path: Path) -> None:
    repo = fx.scout_make_repo(tmp_path)
    git(repo, "rm", "-q", ROLES_REL)
    git(repo, "mv", "docs/DECISIONS.md", "docs/OLD.md")
    fx.scout_commit(repo, "no table yet, decisions at an older path")
    fx.scout_pr_branch(repo)
    fx.write_layout(repo)
    git(repo, "mv", "docs/OLD.md", "docs/DECISIONS.md")
    fx.scout_write(repo, PLAN, fx.scout_plan_text())
    fx.scout_commit(repo, "the PR adds the table and moves decisions")
    fx.scout_on_main(repo)
    old = repo / "docs/OLD.md"
    old.write_text(old.read_text(encoding="utf-8").replace("body one", "body 1"), encoding="utf-8")
    fx.scout_commit(repo, "main edits the older path")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and "no docs/DECISIONS.md" in verdict.reason


@pytest.mark.parametrize("new", [" docs/plans2/,", " docs/plans,"])
def test_a_head_table_that_points_plans_elsewhere_hides_no_plan(tmp_path: Path, new: str) -> None:
    repo = _plan_pr(tmp_path)
    fx.scout_write(repo, ROLES_REL, _moved_table(new=new))
    fx.scout_commit(repo, "the PR's table names another plans directory")
    _main_moves(repo)
    verdict = _judge(repo)
    assert (verdict.kind, verdict.plans) == (msi.STALE, ("PLAN-demo.yaml",)), verdict.reason


@pytest.mark.parametrize(("old", "new", "kind"), [("body one", "body 1", "STALE"), ("body two", "body 2", "CLEAR")])
def test_a_head_table_that_points_decisions_at_a_copy_hides_no_edit(tmp_path: Path, old: str, new: str, kind: str) -> None:
    repo = _plan_pr(tmp_path)
    fx.scout_write(repo, ROLES_REL, _moved_table(" docs/DECISIONS.md,", " docs/DECISIONS2.md,"))
    fx.scout_write(repo, "docs/DECISIONS2.md", (repo / "docs/DECISIONS.md").read_text(encoding="utf-8"))
    fx.scout_commit(repo, "the PR's table names a copy")
    _main_moves(repo, old, new)
    verdict = _judge(repo)
    assert (verdict.kind, verdict.path) == (kind, "computed"), verdict.reason


@pytest.mark.parametrize("plan_pr", [True, False])
def test_an_unparseable_head_table_refuses(tmp_path: Path, plan_pr: bool) -> None:
    repo = _plan_pr(tmp_path)
    if not plan_pr:
        git(repo, "rm", "-q", PLAN)
    _set_table(repo, "unparseable")
    fx.scout_commit(repo, "break the table")
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and verdict.reason.startswith("pr: the role table does not parse")


def test_an_unparseable_base_table_refuses_a_plan_pr(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    fx.scout_on_main(repo)
    _set_table(repo, "unparseable")
    fx.scout_commit(repo, "break the table")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and verdict.reason.startswith("main: the role table does not parse")


def test_a_conflicting_role_table_refuses_a_plan_pr(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _move(repo, *MOVED_DECISIONS)
    fx.scout_commit(repo, "the PR moves decisions")
    fx.scout_on_main(repo)
    fx.scout_write(repo, ROLES_REL, _moved_table(" docs/DECISIONS.md,", " docs/DECISIONS3.md,"))
    git(repo, "mv", "docs/DECISIONS.md", "docs/DECISIONS3.md")
    fx.scout_commit(repo, "main moves decisions elsewhere")
    git(repo, "checkout", "-q", "pr")
    verdict = _judge(repo)
    assert verdict.kind == msi.UNAVAILABLE and ROLES_REL in verdict.reason


def test_a_pr_that_moves_the_plans_directory_is_judged_from_any_checkout(tmp_path: Path) -> None:
    repo = _plan_pr(tmp_path)
    _move(repo, "docs/plans/", "docs/plans2/")
    fx.scout_commit(repo, "the PR moves plans")
    _main_moves(repo)
    git(repo, "checkout", "-q", "main")
    verdict = _judge(repo)
    assert (verdict.kind, verdict.plans) == (msi.STALE, ("PLAN-demo.yaml",)), verdict.reason


def test_a_role_added_by_the_pr_does_not_refuse(tmp_path: Path) -> None:
    text = (REAL_ROOT / ROLES_REL).read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if " docs/plans/," in line)
    repo = fx.scout_make_repo(tmp_path)
    fx.scout_pr_branch(repo)
    added = row.replace("plans:", "zz_added:", 1).replace("docs/plans/", "docs/zz-added/")
    fx.scout_write(repo, ROLES_REL, text.replace(row, row + "\n" + added))
    fx.scout_commit(repo, "adds a role")
    assert (_judge(repo).kind, _judge(repo).path) == (msi.CLEAR, "no-plan")


def test_cli_outside_any_project_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert msi.main(["--head-ref", "h", "--base-ref", "b"]) == 2
    out = capsys.readouterr().out
    assert out.startswith("MERGE-SCOUT-INPUTS UNAVAILABLE") and "no project root" in out
