"""run_pytest_diff() collectability/heavy-dep-deferral tests -- orchestrator residue (rec-2709
Wave 1), updated for the batched single-invocation collect-only partition (Decision
affected-set-selection: ~30x fewer collect-only subprocess spawns than the prior
one-call-per-file loop)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts.checks._scaffolding import (
    _dist_to_import_name,
    _excluded_and_absent,
    _excluded_heavy_import_names,
    _match_changed_test_path,
    _parse_requirement_dist_names,
    partition_changed_tests_by_collectability,
)
from tests.fixtures.validate_module import _validate

run_pytest_diff = _validate.run_pytest_diff
ROOT = Path(__file__).resolve().parent.parent.parent


def _collect_error_block(path: str, missing_module: str) -> str:
    """A realistic `ERROR collecting <path>` block, matching pytest's actual --collect-only
    output shape (verified empirically) -- one such block per uncollectable file."""
    return (
        f"__________________ ERROR collecting {path} ___________________\n"
        f"ImportError while importing test module '/fake/repo/{path}'.\n"
        "Hint: make sure your test modules/packages have valid Python names.\n"
        "Traceback:\n"
        f"{path}:1: in <module>\n"
        f"    import {missing_module}\n"
        f"E   ModuleNotFoundError: No module named '{missing_module}'\n"
    )


def _skipped_line(path: str, missing_module: str, line: int = 2) -> str:
    """A realistic `-rs` SKIPPED summary line for a module-level pytest.importorskip guard."""
    return f"SKIPPED [1] {path}:{line}: could not import '{missing_module}': No module named '{missing_module}'\n"


class TestExcludedHeavyDeps:
    """Excluded-heavy import-name set derivation from the REAL requirements files (rec-2485).

    Option-A coupling invariant (VTS-16 / dependency-declarations-ci-config): the set is
    derived as (requirements.in distributions) - (requirements-fast.txt distributions), so
    moving ruff/mypy/pytest* into requirements-dev.in does not affect it -- those tools stay
    declared in requirements-fast.txt too, and requirements-dev.in is not a term in the
    derivation at all. The one exception is pytest-cov: it was prod-only (never in
    requirements-fast.txt) and moved to the dev floors, so it drops out of "full" and therefore
    out of the excluded set. This single-member pytest_cov delta is intended and harmless --
    pytest-cov is a coverage-report tool, not a heavy runtime import any test module needs
    deferred at collection time, and every heavy runtime dep stays excluded.

    The `full` term is the DECLARED floor file, never the compiled closure: sourcing it from
    requirements.txt would admit every transitive pin into the excluded set (see
    test_transitive_only_pin_never_enters_the_excluded_set). `ulid` (the python-ulid dist) is no
    longer excluded (rec-4077): it is now a declared requirements-fast.txt floor, matching
    requirements.in's specifier.
    """

    def test_heavy_deps_in_excluded_set(self) -> None:
        excluded = _excluded_heavy_import_names()
        for name in (
            "boto3",
            "duckdb",
            "psycopg2",
            "requests",
            "radon",
        ):
            assert name in excluded, f"{name} should be excluded (heavy, requirements.in-only)"

    def test_fast_tier_deps_not_in_excluded_set(self) -> None:
        excluded = _excluded_heavy_import_names()
        for name in ("ruff", "mypy", "pytest", "pyyaml", "pydantic", "ulid"):
            assert name not in excluded, f"{name} is present in requirements-fast.txt; must not be excluded"

    def test_moved_dev_tools_not_in_excluded_set_post_move(self) -> None:
        """Regression (VTS-16 / Option A): pytest/ruff/mypy moved from requirements.txt to
        the dev floors must stay OUT of the excluded set -- they remain declared in
        requirements-fast.txt, which is the only thing that keeps a name out of the
        (requirements.in - requirements-fast.txt) difference."""
        excluded = _excluded_heavy_import_names()
        for name in ("pytest", "ruff", "mypy"):
            assert name not in excluded, f"{name} moved to the dev floors but must still not be excluded"

    def test_transitive_only_pin_never_enters_the_excluded_set(self) -> None:
        """Regression: the derivation reads requirements.in (floors), never requirements.txt (the
        compiled closure). A distribution that exists ONLY as a transitive pin in the compiled
        output -- here `certifi`, pulled in by requests/httpx and declared by nothing -- must stay
        out of the excluded set, or affected-set selection stops being strictly additive
        (Decision 135)."""
        compiled = _parse_requirement_dist_names(ROOT / "requirements.txt")
        declared = _parse_requirement_dist_names(ROOT / "requirements.in")
        transitive_only = compiled - declared
        assert "certifi" in transitive_only, "fixture assumption: certifi is a transitive-only pin"
        excluded = _excluded_heavy_import_names()
        leaked = sorted(name for name in transitive_only if _dist_to_import_name(name) in excluded)
        assert not leaked, f"transitive-only pins leaked into the excluded-heavy set: {leaked}"

    def test_excluded_set_is_derived_from_the_declared_floor_file(self) -> None:
        """The set equals (requirements.in - requirements-fast.txt) exactly -- pinning the terms,
        not just their consequences, so a repoint at either term is caught here."""
        expected = {
            _dist_to_import_name(dist)
            for dist in _parse_requirement_dist_names(ROOT / "requirements.in")
            - _parse_requirement_dist_names(ROOT / "requirements-fast.txt")
        }
        assert _excluded_heavy_import_names() == expected

    def test_parse_requirement_dist_names_missing_file_returns_empty_set(self, tmp_path: Path) -> None:
        assert _parse_requirement_dist_names(tmp_path / "nonexistent-requirements.txt") == set()


class TestExcludedAndAbsent:
    def test_none_missing_returns_none(self) -> None:
        assert _excluded_and_absent(None, {"torch"}) is None

    def test_empty_string_missing_returns_none(self) -> None:
        assert _excluded_and_absent("", {"torch"}) is None


class TestMatchChangedTestPath:
    """Direct coverage of _match_changed_test_path's exact/suffix/no-match branches."""

    def test_exact_match(self) -> None:
        assert _match_changed_test_path("tests/test_a.py", ["tests/test_a.py", "tests/test_b.py"]) == "tests/test_a.py"

    def test_suffix_match_for_absolute_or_rootdir_variant(self) -> None:
        assert _match_changed_test_path("/repo/tests/test_a.py", ["tests/test_a.py"]) == "tests/test_a.py"

    def test_no_match_returns_none(self) -> None:
        assert _match_changed_test_path("tests/test_unrelated.py", ["tests/test_a.py"]) is None

    def test_directory_target_with_token_outside_it_is_skipped(self, tmp_path: Path) -> None:
        """Coverage-debt payoff: a `changed_tests` entry that is a DIRECTORY is probed via
        `candidate.relative_to(target)`, which raises ValueError (caught -> continue) when the
        echoed token resolves OUTSIDE that directory -- exercised here with a real tmp_path tree
        so the directory-branch code actually runs, not merely the exact/suffix branches above."""
        test_dir = tmp_path / "tests" / "some_pkg"
        test_dir.mkdir(parents=True)
        (test_dir / "test_inside.py").write_text("", encoding="utf-8")
        other_dir = tmp_path / "elsewhere"
        other_dir.mkdir()
        outside_file = other_dir / "test_outside.py"
        outside_file.write_text("", encoding="utf-8")

        result = _match_changed_test_path(str(outside_file), ["tests/some_pkg"], repo_root=tmp_path)
        assert result is None

    def test_directory_target_with_token_inside_it_matches(self, tmp_path: Path) -> None:
        test_dir = tmp_path / "tests" / "some_pkg"
        test_dir.mkdir(parents=True)
        inside_file = test_dir / "test_inside.py"
        inside_file.write_text("", encoding="utf-8")

        result = _match_changed_test_path(str(inside_file), ["tests/some_pkg"], repo_root=tmp_path)
        assert result == "tests/some_pkg/test_inside.py"


class TestBatchedCollectOnlyInvocation:
    """The partition runs as a SINGLE batched pytest --collect-only invocation, never one
    subprocess per file (Decision affected-set-selection, VP step 11)."""

    def test_single_invocation_for_multiple_files(self) -> None:
        calls: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            calls.append(list(cmd))
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("scripts.checks._common.run", side_effect=mock_run):
            partition_changed_tests_by_collectability(["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"])

        assert len(calls) == 1, f"expected exactly one collect-only subprocess call, got {len(calls)}"
        cmd = calls[0]
        assert "tests/test_a.py" in cmd
        assert "tests/test_b.py" in cmd
        assert "tests/test_c.py" in cmd

    def test_empty_changed_tests_makes_no_call(self) -> None:
        with patch("scripts.checks._common.run", side_effect=AssertionError("run must not be called")):
            runnable, deferred = partition_changed_tests_by_collectability([])
        assert runnable == []
        assert deferred == []


class TestMixedBatchAttribution:
    """A MIXED batch (one uncollectable file + several runnable ones) defers ONLY the
    uncollectable file and runs the rest -- under the single batched invocation (VP step 11)."""

    def test_mixed_batch_defers_only_the_bad_file(self) -> None:
        good_files = ["tests/test_good_a.py", "tests/test_good_b.py"]
        bad_file = "tests/test_bad_heavy.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(bad_file, "duckdb")
            result.stderr = ""
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([*good_files, bad_file])

        assert sorted(runnable) == sorted(good_files)
        assert deferred == [(bad_file, "duckdb")]

    def test_two_distinct_bad_files_both_attributed(self) -> None:
        good_file = "tests/test_good.py"
        bad_file_1 = "tests/test_bad_1.py"
        bad_file_2 = "tests/test_bad_2.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(bad_file_1, "duckdb") + _collect_error_block(bad_file_2, "duckdb")
            result.stderr = ""
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([good_file, bad_file_1, bad_file_2])

        assert runnable == [good_file]
        assert dict(deferred) == {bad_file_1: "duckdb", bad_file_2: "duckdb"}


class TestFastTierCollectability:
    """Classifier routing: (collect-only signal for THIS file) -> (runnable | deferred) (rec-2485).

    Every heavy-dep-absence case below monkeypatches importlib.util.find_spec because duckdb
    (and the other heavy deps) are actually installed in this dev venv -- only requirements-fast.txt
    (the pr-validate CI job) omits them, so genuine absence must be simulated here.
    """

    def test_heavy_dep_collection_error_defers(self) -> None:
        """A collect-only error whose root cause is a genuinely-absent excluded-heavy dep defers."""
        test_file = "tests/test_some_heavy_dep_file.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(test_file, "duckdb")
            result.stderr = ""
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == []
        assert deferred == [(test_file, "duckdb")]

    def test_runtime_failure_hard_fails(self) -> None:
        """A file that collects fine but fails at runtime (pytest exit 1) still hard-fails the gate."""

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.stdout = ""
            result.stderr = ""
            result.returncode = 0 if "--collect-only" in cmd else 1
            return result

        failed: list[str] = []
        with patch("scripts.checks._common.run", side_effect=mock_run):
            run_pytest_diff(["tests/test_something.py"], failed)

        assert failed == ["Tests (pytest)"]

    def test_non_heavy_modulenotfound_routes_to_runnable(self) -> None:
        """A collection error naming a repo-local (non-excluded) module routes to runnable."""
        test_file = "tests/test_something.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(test_file, "scripts.some_deleted_module")
            result.stderr = ""
            return result

        with patch("scripts.checks._common.run", side_effect=mock_run):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == [test_file]
        assert deferred == []

    def test_syntaxerror_collection_error_hard_fails(self) -> None:
        """A collection error with NO 'No module named' line (SyntaxError) routes to runnable, not deferred."""
        test_file = "tests/test_broken.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = (
                f"__________________ ERROR collecting {test_file} ___________________\n"
                f"{test_file}:3: SyntaxError: invalid syntax\n"
            )
            result.stderr = ""
            return result

        with patch("scripts.checks._common.run", side_effect=mock_run):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == [test_file]
        assert deferred == []

    def test_cannot_import_name_hard_fails(self) -> None:
        """A collection error carrying 'ImportError: cannot import name' (no 'No module named') hard-fails."""
        test_file = "tests/test_broken_import.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = (
                f"__________________ ERROR collecting {test_file} ___________________\n"
                "E   ImportError: cannot import name 'Thing' from 'scripts.foo'\n"
            )
            result.stderr = ""
            return result

        with patch("scripts.checks._common.run", side_effect=mock_run):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == [test_file]
        assert deferred == []

    def test_present_module_not_deferred(self) -> None:
        """A ModuleNotFoundError naming an excluded-heavy dep that IS importable (find_spec not None) is not deferred."""
        test_file = "tests/test_some_heavy_dep_file.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(test_file, "duckdb")
            result.stderr = ""
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=MagicMock()),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == [test_file]
        assert deferred == []

    def test_collect_only_passes_rs_flag(self) -> None:
        """`-rs` must be in the --collect-only invocation -- without it, a module-level
        pytest.importorskip's skip reason (which carries the 'No module named' signature) never
        appears in captured output, and the file is misrouted to runnable (rec-2707 CI follow-up)."""

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.stdout = ""
            result.stderr = ""
            result.returncode = 0
            return result

        with patch("scripts.checks._common.run", side_effect=mock_run) as mock_common_run:
            partition_changed_tests_by_collectability(["tests/test_something.py"])

        collect_only_cmd = mock_common_run.call_args[0][0]
        assert "-rs" in collect_only_cmd

    def test_module_level_importorskip_defers_not_runnable(self) -> None:
        """A module-level `pytest.importorskip("duckdb")` guard makes --collect-only exit 5
        (NO_TESTS_COLLECTED, a graceful skip -- not a collection error) with the skip reason
        only visible via -rs. This must defer, not route to runnable (rec-2707 CI follow-up:
        tests/test_ops_data_portal.py hit this when it was the sole changed test file -- the
        real run then collected 0 distributable items under -n auto and reddened the gate)."""
        test_file = "tests/test_ops_data_portal.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 5
            result.stderr = ""
            result.stdout = (
                "collected 0 items / 1 skipped\n\n"
                "=========================== short test summary info ============================\n"
                f"{_skipped_line(test_file, 'duckdb', line=33)}"
                "========================= no tests collected in 0.06s ==========================\n"
            )
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == []
        assert deferred == [(test_file, "duckdb")]

    def test_module_level_importorskip_gate_not_reddened_end_to_end(self) -> None:
        """End-to-end: run_pytest_diff must not append 'Tests (pytest)' to failed when the sole
        changed file defers on a module-level importorskip (rec-2707 CI follow-up)."""
        test_file = "tests/test_ops_data_portal.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 5
            result.stderr = ""
            result.stdout = _skipped_line(test_file, "duckdb", line=33)
            return result

        failed: list[str] = []
        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            run_pytest_diff([test_file], failed)

        assert failed == []

    def test_module_level_importorskip_alongside_good_file_returncode_zero(self) -> None:
        """A self-skipping file alongside at least one good file in the SAME batch exits 0
        overall (verified empirically) -- per-file SKIPPED-line attribution must still fire
        even when the batch's overall returncode is 0, not gated on nonzero."""
        good_file = "tests/test_good.py"
        skip_file = "tests/test_ops_data_portal.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 0
            result.stderr = ""
            result.stdout = _skipped_line(skip_file, "duckdb", line=33)
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([good_file, skip_file])

        assert runnable == [good_file]
        assert deferred == [(skip_file, "duckdb")]

    def test_reader_client_defers_when_duckdb_absent(self) -> None:
        """Real-file proof: a real heavy-dep test module (the DuckLake reader client mirror
        package, which imports duckdb at module scope) lands in `deferred`, not `failed`, when
        duckdb is simulated absent via find_spec -- the PR #405 shape."""
        test_file = "tests/common/ducklake_reader_client/test_ducklake_reader.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(test_file, "duckdb")
            result.stderr = ""
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([test_file])

        assert runnable == []
        assert deferred == [(test_file, "duckdb")]


class TestRunPytestDiff:
    """Orchestration behaviours of run_pytest_diff() -- the consumer moved out of validate.py (rec-2485)."""

    def test_no_op_when_no_changed_tests(self) -> None:
        failed: list[str] = []
        with patch("scripts.checks._common.run", side_effect=AssertionError("run must not be called")):
            run_pytest_diff([], failed)
        assert failed == []

    def test_prints_loud_warning_and_does_not_redden_when_all_defer(self, capsys: pytest.CaptureFixture) -> None:
        test_file = "tests/common/ducklake_reader_client/test_ducklake_reader.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = _collect_error_block(test_file, "duckdb")
            result.stderr = ""
            return result

        failed: list[str] = []
        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            run_pytest_diff([test_file], failed)

        captured = capsys.readouterr()
        assert "DEFERRED TO FULL TIER" in captured.out
        assert test_file in captured.out
        assert "duckdb" in captured.out
        assert failed == []


class TestRunPytestDiffSingleExecution:
    """Common-case single execution (acceptance criterion 1): when every changed test file
    collects and passes, run_pytest_diff issues EXACTLY ONE non-collect-only pytest invocation
    over the runnable set, fed by EXACTLY ONE batched --collect-only invocation -- no proactive
    per-file isolated probe, no per-file collect-only subprocess."""

    def test_runs_pytest_exactly_once_in_mixed_case(self) -> None:
        """tests/common/ducklake_reader_client/test_ducklake_reader.py defers at --collect-only (never gets a real run at all);
        tests/test_validate.py collects fine and passes, so it gets exactly one real run --
        both resolved from a SINGLE batched --collect-only invocation."""
        captured_cmds: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            captured_cmds.append(list(cmd))
            result = MagicMock()
            if "--collect-only" in cmd:
                result.returncode = 2
                result.stdout = _collect_error_block("tests/common/ducklake_reader_client/test_ducklake_reader.py", "duckdb")
                result.stderr = ""
            else:
                result.returncode = 0
                result.stdout = ""
                result.stderr = ""
            return result

        failed: list[str] = []
        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            run_pytest_diff(["tests/common/ducklake_reader_client/test_ducklake_reader.py", "tests/test_validate.py"], failed)

        collect_only_cmds = [c for c in captured_cmds if "--collect-only" in c]
        assert len(collect_only_cmds) == 1, f"expected exactly one collect-only invocation, got: {collect_only_cmds}"
        real_run_cmds = [c for c in captured_cmds if "pytest" in c and "--collect-only" not in c]
        assert len(real_run_cmds) == 1, f"expected exactly one real pytest run, got: {real_run_cmds}"
        assert "tests/test_validate.py" in real_run_cmds[0]
        assert "tests/common/ducklake_reader_client/test_ducklake_reader.py" not in real_run_cmds[0]
        # Coverage is measured after the test run, never in it.
        assert not any(flag.startswith("--cov") for flag in real_run_cmds[0])
        assert failed == []

    def test_runs_pytest_exactly_once_when_all_runnable_pass(self) -> None:
        captured_cmds: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            captured_cmds.append(list(cmd))
            result = MagicMock()
            result.stdout = ""
            result.stderr = ""
            result.returncode = 0
            return result

        failed: list[str] = []
        with patch("scripts.checks._common.run", side_effect=mock_run):
            run_pytest_diff(["tests/test_a.py", "tests/test_b.py"], failed)

        real_run_cmds = [c for c in captured_cmds if "pytest" in c and "--collect-only" not in c]
        assert len(real_run_cmds) == 1, f"expected exactly one real pytest run, got: {real_run_cmds}"
        assert "tests/test_a.py" in real_run_cmds[0]
        assert "tests/test_b.py" in real_run_cmds[0]
        # Coverage is measured after the test run, never in it.
        assert not any(flag.startswith("--cov") for flag in real_run_cmds[0])
        assert failed == []


class TestLastBlockAttributionBounding:
    """VTS-04 M1: the LAST ERROR-collecting block must not swallow a trailing short-summary-info
    line belonging to an EARLIER file -- a genuinely-broken last file (its own error unrelated
    to any heavy dep) must route to runnable, never mis-deferred to the earlier file's dep."""

    def test_trailing_summary_line_not_attributed_to_last_file(self) -> None:
        heavy_file = "tests/test_heavy_earlier.py"
        broken_file = "tests/test_broken_last.py"

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            result.returncode = 2
            result.stdout = (
                _collect_error_block(heavy_file, "duckdb")
                + f"__________________ ERROR collecting {broken_file} ___________________\n"
                "E   ImportError: cannot import name 'Thing' from 'scripts.foo'\n"
                "=========================== short test summary info ============================\n"
                f"ERROR {heavy_file} - ModuleNotFoundError: No module named 'duckdb'\n"
                f"ERROR {broken_file} - ImportError: cannot import name 'Thing' from 'scripts.foo'\n"
                "=========================== 2 errors in 0.12s ============================\n"
            )
            result.stderr = ""
            return result

        with (
            patch("scripts.checks._common.run", side_effect=mock_run),
            patch("importlib.util.find_spec", return_value=None),
        ):
            runnable, deferred = partition_changed_tests_by_collectability([heavy_file, broken_file])

        assert broken_file in runnable, "the genuinely-broken last file must redden, not mis-defer"
        assert dict(deferred) == {heavy_file: "duckdb"}
