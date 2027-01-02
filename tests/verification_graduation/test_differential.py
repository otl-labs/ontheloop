"""run_differential / worktree classes (Decision 176 concern-split
decomposition of the former tests/test_verification_graduation.py monolith), moved verbatim.

Covers: the KERNEL differential (a real git worktree revert against origin/main on a synthetic
repo -- tautological entry rejected, genuine entry admitted), the VERIFIER differential
(synthetic new hermetic verifier -- tautological rejected, genuine admitted; non-hermetic
advisory-skipped), the rec-2655 importorskip-guarded skip predicate, and fail-loud-on-error
assertions.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest

from scripts import verification_graduation as vg
from scripts.checks.verification import _graduation_git as _gg
from scripts.verification_checks import CheckStatus

from .conftest import _commit_all, _git, _init_repo

# ---------------------------------------------------------------------------
# TestKernelDifferential (c2) -- real git worktree revert on a synthetic repo
# ---------------------------------------------------------------------------


class TestKernelDifferential:
    def _build_repo(self, tmp_path: Path, base_has_sentinel: bool) -> Path:
        repo = tmp_path / "repo"
        _init_repo(repo)
        (repo / "target.txt").write_text("sentinel\n" if base_has_sentinel else "nothing here\n", encoding="utf-8")
        (repo / "note.txt").write_text("base\n", encoding="utf-8")
        base_sha = _commit_all(repo, "base")
        _git(repo, ["update-ref", "refs/remotes/origin/main", base_sha])
        (repo / "target.txt").write_text("sentinel\n", encoding="utf-8")
        (repo / "note.txt").write_text("head\n", encoding="utf-8")
        _commit_all(repo, "head")
        return repo

    def test_genuine_entry_is_admitted(self, tmp_path: Path) -> None:
        """origin/main lacks the sentinel (FAIL); HEAD/live has it (PASS) -> admitted."""
        repo = self._build_repo(tmp_path, base_has_sentinel=False)
        row = {
            "check_id": "genuine",
            "primitive_slot": "grep_count",
            "check_spec": {"path": "target.txt", "pattern": "sentinel", "operator": "eq", "count": 1},
        }
        outcome = vg.run_differential(row, repo_root=repo)
        assert outcome.admitted, outcome.reason

    def test_verdicts_unchanged_with_worktree_for(self, tmp_path: Path) -> None:
        repo = self._build_repo(tmp_path, base_has_sentinel=False)
        taut = self._build_repo(tmp_path / "t", base_has_sentinel=True)
        spec = {"path": "target.txt", "pattern": "sentinel", "operator": "eq", "count": 1}
        row = {"check_id": "genuine", "primitive_slot": "grep_count", "check_spec": spec}
        for root, admitted in ((repo, True), (taut, False)):
            with _gg.shared_worktrees(root) as wt:
                given = vg.run_differential(row, repo_root=root, worktree_for=wt.get)
            assert given.admitted is admitted
            assert vg.run_differential(row, repo_root=root).admitted is admitted

    def test_tautological_entry_is_rejected(self, tmp_path: Path) -> None:
        """origin/main ALSO has the sentinel -- passes on both trees -> rejected, not admitted."""
        repo = self._build_repo(tmp_path, base_has_sentinel=True)
        row = {
            "check_id": "tautological",
            "primitive_slot": "grep_count",
            "check_spec": {"path": "target.txt", "pattern": "sentinel", "operator": "eq", "count": 1},
        }
        outcome = vg.run_differential(row, repo_root=repo)
        assert not outcome.admitted
        assert "not admitted" in outcome.reason

    def test_check_failing_on_head_is_not_admitted(self, tmp_path: Path) -> None:
        repo = self._build_repo(tmp_path, base_has_sentinel=False)
        row = {
            "check_id": "wrong-pattern",
            "primitive_slot": "grep_count",
            "check_spec": {"path": "target.txt", "pattern": "does-not-exist-anywhere", "operator": "eq", "count": 1},
        }
        outcome = vg.run_differential(row, repo_root=repo)
        assert not outcome.admitted
        assert "does not pass on HEAD" in outcome.reason

    def test_worktree_revert_is_real_not_simulated(self, tmp_path: Path) -> None:
        """The revert_runner actually checks out origin/main via `git worktree add` (no CheckResult stubbing)."""
        repo = self._build_repo(tmp_path, base_has_sentinel=False)
        row = {
            "check_id": "real-worktree",
            "primitive_slot": "file_presence",
            "check_spec": {"path": "only-on-head.txt", "mode": "exists"},
        }
        (repo / "only-on-head.txt").write_text("x", encoding="utf-8")
        _commit_all(repo, "add head-only file")
        outcome = vg.run_differential(row, repo_root=repo)
        assert outcome.admitted, outcome.reason

    def test_materialize_error_during_differential_raises(self, tmp_path: Path) -> None:
        repo = self._build_repo(tmp_path, base_has_sentinel=False)
        row = {"check_id": "bad-slot", "primitive_slot": "not_a_real_slot", "check_spec": {}}
        with pytest.raises(vg.GraduationError):
            vg.run_differential(row, repo_root=repo)

    def test_worktree_add_failure_raises(self, tmp_path: Path) -> None:
        """A bogus ref (no origin/main configured) surfaces as GraduationError, not a silent skip."""
        repo = tmp_path / "not-a-repo"
        repo.mkdir()
        row = {
            "check_id": "no-repo",
            "primitive_slot": "file_presence",
            "check_spec": {"path": "x.txt", "mode": "absent"},
        }
        with pytest.raises(vg.GraduationError, match="git worktree add failed"):
            vg.run_differential(row, repo_root=repo)


# ---------------------------------------------------------------------------
# rec-2655: importorskip-guarded skip predicate (narrow co-occurrence, fail-closed)
# ---------------------------------------------------------------------------


def _write_guarded_test_file(repo: Path, dep: str) -> str:
    rel = "tests/test_guarded_fixture.py"
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"import pytest\n\nfoo = pytest.importorskip({dep!r})\n\n\ndef test_x() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    return rel


def test_importorskip_node_is_skipped_not_failed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    rel = _write_guarded_test_file(repo, "totally_fake_module_xyz")
    row = {
        "check_id": "guarded",
        "primitive_slot": "test_selector",
        "check_spec": {"node_id": f"{rel}::test_x"},
    }
    fail_result = vg.CheckResult(
        status=CheckStatus.FAIL,
        message="pytest node failed",
        actual="collected 0 items / 1 error\nERROR: found no collectors for the given node_id\n",
    )
    with (
        mock.patch.object(vg, "materialize_check_in_tree", return_value=mock.Mock(run=lambda: fail_result)),
        mock.patch.object(vg, "_excluded_heavy_import_names", return_value={"totally_fake_module_xyz"}),
    ):
        outcome = vg.run_differential(row, repo_root=repo)
    assert outcome.admitted is False
    assert outcome.skipped is True
    assert "importorskip-guarded" in outcome.reason


def test_genuine_failure_is_not_skipped(tmp_path: Path) -> None:
    """A node that really fails (no importorskip guard, no 'found no collectors' shape)
    stays the existing hard-fail path -- the skip predicate must not mask it (Decision 55)."""
    repo = tmp_path / "repo"
    rel = _write_guarded_test_file(repo, "totally_fake_module_xyz")
    row = {
        "check_id": "genuine-fail",
        "primitive_slot": "test_selector",
        "check_spec": {"node_id": f"{rel}::test_x"},
    }
    fail_result = vg.CheckResult(
        status=CheckStatus.FAIL,
        message="pytest node failed",
        actual="FAILED tests/test_guarded_fixture.py::test_x - AssertionError\n",
    )
    with (
        mock.patch.object(vg, "materialize_check_in_tree", return_value=mock.Mock(run=lambda: fail_result)),
        mock.patch.object(vg, "_excluded_heavy_import_names", return_value={"totally_fake_module_xyz"}),
    ):
        outcome = vg.run_differential(row, repo_root=repo)
    assert outcome.admitted is False
    assert outcome.skipped is False
    assert "does not pass on HEAD" in outcome.reason


def test_differential_outcome_skipped_defaults_false() -> None:
    assert vg.DifferentialOutcome(admitted=True, reason="x").skipped is False


class TestSkipPredicateEdgeCases:
    """Direct coverage for the _module_level_importorskip_dep / _differential_skip_reason
    branches not exercised by the two module-level tests above."""

    def test_importorskip_dep_missing_file_returns_none(self, tmp_path: Path) -> None:
        assert vg._module_level_importorskip_dep(tmp_path / "does-not-exist.py") is None

    def test_importorskip_dep_no_guard_returns_none(self, tmp_path: Path) -> None:
        f = tmp_path / "plain.py"
        f.write_text("def test_x():\n    assert True\n", encoding="utf-8")
        assert vg._module_level_importorskip_dep(f) is None

    def test_skip_reason_empty_node_id_returns_none(self) -> None:
        row = {"primitive_slot": "test_selector", "check_spec": {}}
        live = vg.CheckResult(status=CheckStatus.FAIL, message="x", actual="")
        assert vg._differential_skip_reason(row, live, Path(".")) is None

    def test_skip_reason_no_guard_in_file_returns_none(self, tmp_path: Path) -> None:
        rel = "tests/test_unguarded.py"
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_x():\n    assert True\n", encoding="utf-8")
        row = {"primitive_slot": "test_selector", "check_spec": {"node_id": f"{rel}::test_x"}}
        live = vg.CheckResult(
            status=CheckStatus.FAIL,
            message="x",
            actual="collected 0 items / 1 error\nERROR: found no collectors for the given node_id\n",
        )
        assert vg._differential_skip_reason(row, live, tmp_path) is None

    def test_skip_reason_guarded_dep_not_excluded_returns_none(self, tmp_path: Path) -> None:
        """The importorskip guard names a real, always-importable module (os) -- present, so
        _excluded_and_absent's absence half fails and the co-occurrence does not hold."""
        rel = "tests/test_guarded_but_present.py"
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("import pytest\n\nfoo = pytest.importorskip('os')\n", encoding="utf-8")
        row = {"primitive_slot": "test_selector", "check_spec": {"node_id": f"{rel}::test_x"}}
        live = vg.CheckResult(
            status=CheckStatus.FAIL,
            message="x",
            actual="collected 0 items / 1 error\nERROR: found no collectors for the given node_id\n",
        )
        assert vg._differential_skip_reason(row, live, tmp_path) is None


class TestInjectedRevertRunnerAndFailLoud:
    def test_make_worktree_revert_runner_real_checkout(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _init_repo(repo)
        (repo / "f.txt").write_text("base\n", encoding="utf-8")
        base_sha = _commit_all(repo, "base")
        _git(repo, ["update-ref", "refs/remotes/origin/main", base_sha])
        (repo / "f.txt").write_text("head\n", encoding="utf-8")
        _commit_all(repo, "head")

        row = {
            "check_id": "revert-runner-check",
            "primitive_slot": "grep_count",
            "check_spec": {"path": "f.txt", "pattern": "head", "operator": "eq", "count": 1},
        }
        runner = vg.make_worktree_revert_runner(row, ref="origin/main", repo_root=repo)
        result = runner(vg.materialize_check_in_tree(row, repo))
        assert result.status == CheckStatus.FAIL

    def test_git_worktree_cleans_up_on_success(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _init_repo(repo)
        (repo / "f.txt").write_text("x\n", encoding="utf-8")
        _commit_all(repo, "base")
        with vg.git_worktree("HEAD", repo_root=repo) as wt:
            assert wt.exists()
            captured = wt
        assert not captured.exists()

    def test_git_worktree_raises_on_bad_ref(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _init_repo(repo)
        (repo / "f.txt").write_text("x\n", encoding="utf-8")
        _commit_all(repo, "base")
        with pytest.raises(vg.GraduationError, match="git worktree add failed"):
            with vg.git_worktree("refs/heads/does-not-exist", repo_root=repo):
                pass  # pragma: no cover

    def test_git_worktree_falls_back_to_prune_on_remove_failure(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = tmp_path / "repo"
        _init_repo(repo)
        (repo / "f.txt").write_text("x\n", encoding="utf-8")
        _commit_all(repo, "base")

        real_run_git = _gg.run_git
        calls: list[list[str]] = []

        def fake_run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
            calls.append(args)
            if args[:2] == ["worktree", "remove"]:
                return subprocess.CompletedProcess(args=["git", *args], returncode=1, stdout="", stderr="simulated failure")
            return real_run_git(args, cwd)

        monkeypatch.setattr(_gg, "run_git", fake_run_git)
        with vg.git_worktree("HEAD", repo_root=repo):
            pass
        assert any(a[:2] == ["worktree", "prune"] for a in calls), calls
