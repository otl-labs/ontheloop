"""Edge cases per plan_lint derivation on tmp-path fixture repos."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import registry
from scripts.checks._schema import Entry
from scripts.paths import current
from scripts.roadmap import plan_lint
from tests.fixtures import plan_lint_fixtures as fx
from tests.fixtures.declared_testpaths import declare_source_roots

_FAKE = Entry(
    name="validate_thing",
    module="scripts.checks.fake.validate_thing",
    attr="validate_thing",
    pre=True,
    pre_globs=("scripts/checks/fake/**",),
)
_MODULE = "scripts/checks/fake/validate_thing.py"


def _derive(root: Path, plan: dict, *, report: bool = False, homes: bool = True) -> plan_lint.LintResult:
    from scripts import test_coverage_checker as tcc

    fx.write_contract(root)
    with patch.object(registry, "_ALL_ENTRIES", {_FAKE.name: _FAKE}), patch.object(tcc, "ROOT", root):
        if homes:
            for row in plan["scope"]:
                home = tcc.map_source_to_test(root / row["file"]) if row["file"].endswith(".py") else None
                if home is not None and home.suffix == ".py" and not home.exists():
                    fx.write(root, home.relative_to(root).as_posix(), "")
        return plan_lint.derive(plan, root, report=report)


def _import_plan(target: str, *extra: tuple[str, str, str]) -> dict:
    plan = fx.make_plan((_MODULE, "Modify", "p"), *extra)
    plan["scope"][0]["new_imports"] = [target]
    return plan


class TestPreGlobClosure:
    def test_edge_to_an_existing_module_requires_the_manifest(self, tmp_path: Path) -> None:
        fx.write_closure_repo(tmp_path)
        result = _derive(tmp_path, _import_plan("scripts.hublib"))
        assert len(result.gating) == 1
        assert "scripts/hublib.py" in result.gating[0] and "scripts/checks/fake/_manifest.py" in result.gating[0]

    def test_a_module_of_a_nested_package_is_reached_by_its_import_name(self, tmp_path: Path) -> None:
        declare_source_roots(tmp_path, "scripts", "packages/x/src/lib")
        fx.write_closure_repo(tmp_path)
        plan = _import_plan("lib.new", ("packages/x/src/lib/new.py", "Create", "p"))
        result = _derive(tmp_path, plan, homes=False)
        assert any("packages/x/src/lib/new.py" in line and "outside the pre_globs" in line for line in result.gating)
        assert any(line.startswith("coverage home missing: packages/x/src/lib/new.py ") for line in result.gating)

    def test_manifest_in_scope_discharges_it(self, tmp_path: Path) -> None:
        fx.write_closure_repo(tmp_path)
        plan = _import_plan("scripts.hublib", ("scripts/checks/fake/_manifest.py", "Modify", "p"))
        assert _derive(tmp_path, plan).gating == []

    @pytest.mark.parametrize("created", ["scripts/newlib.py", "scripts/newpkg/__init__.py"])
    def test_edge_to_a_not_yet_created_module(self, tmp_path: Path, created: str) -> None:
        fx.write_closure_repo(tmp_path)
        module = created.removesuffix("/__init__.py").removesuffix(".py").replace("/", ".")
        result = _derive(tmp_path, _import_plan(module, (created, "Create", "p")))
        assert len(result.gating) == 1 and created in result.gating[0]

    def test_already_covered_edge_gives_nothing(self, tmp_path: Path) -> None:
        fx.write_closure_repo(tmp_path)
        fx.write(tmp_path, "scripts/checks/fake/helper.py", "X = 1\n")
        assert _derive(tmp_path, _import_plan("scripts.checks.fake.helper")).gating == []

    def test_no_import_view_is_built_without_new_imports(self, tmp_path: Path) -> None:
        fx.write_closure_repo(tmp_path)
        plan = fx.make_plan((_MODULE, "Modify", "p"))
        with patch("scripts.dependency_graph.build_graph", side_effect=AssertionError("built")):
            assert _derive(tmp_path, plan, report=False).gating == []

    def test_report_lists_a_reached_module_with_no_new_imports(self, tmp_path: Path) -> None:
        fx.write_closure_repo(tmp_path)
        result = _derive(tmp_path, fx.make_plan((_MODULE, "Modify", "p")), report=True)
        assert any(_MODULE in line and "validate_thing" in line for line in result.advisory)


class TestAccountingBaseline:
    def test_baselined_module_modify_requires_the_baseline_file(self, tmp_path: Path) -> None:
        fx.write_baseline(tmp_path, ["validate_thing"])
        result = _derive(tmp_path, fx.make_plan((_MODULE, "Modify", "p")))
        assert len(result.gating) == 1 and "validate_thing" in result.gating[0]

    def test_baseline_file_in_scope_or_unbaselined_check_is_clean(self, tmp_path: Path) -> None:
        fx.write_baseline(tmp_path, ["validate_thing"])
        plan = fx.make_plan((_MODULE, "Modify", "p"), ("ontheloop/checks/accounting_baseline.yaml", "Modify", "p"))
        assert _derive(tmp_path, plan).gating == []
        fx.write_baseline(tmp_path, ["validate_other"])
        assert _derive(tmp_path, fx.make_plan((_MODULE, "Modify", "p"))).gating == []


class TestClassD:
    def test_class_d_without_an_amendment_log_yet_is_named(self, tmp_path: Path) -> None:
        fx.write_class_d(tmp_path, "docs/contracts/d.yaml", with_log=False)
        result = _derive(tmp_path, fx.make_plan(("docs/contracts/d.yaml", "Modify", "adds a field")))
        assert len(result.gating) == 1 and "amendment_log" in result.gating[0]

    def test_purpose_naming_the_entry_discharges_it(self, tmp_path: Path) -> None:
        fx.write_class_d(tmp_path, "docs/contracts/d.yaml", with_log=True)
        assert _derive(tmp_path, fx.make_plan(("docs/contracts/d.yaml", "Modify", "one new amendment_log entry"))).gating == []

    def test_class_c_contract_is_left_alone(self, tmp_path: Path) -> None:
        fx.write_yaml(tmp_path, "docs/contracts/c.yaml", {"contract": {"class": "C"}, "amendment_log": []})
        assert _derive(tmp_path, fx.make_plan(("docs/contracts/c.yaml", "Modify", "p"))).gating == []


class TestRegistryShard:
    def test_shard_naming_a_modified_test_needs_a_disposition(self, tmp_path: Path) -> None:
        rel = fx.write_shard(tmp_path, "keep-me", "tests/test_a.py::test_x")
        result = _derive(tmp_path, fx.make_plan(("tests/test_a.py", "Modify", "p")))
        assert len(result.gating) == 1 and rel in result.gating[0]
        assert _derive(tmp_path, fx.make_plan(("tests/test_a.py", "Delete", "p"))).gating

    def test_shard_in_scope_or_kept_by_check_id_is_clean(self, tmp_path: Path) -> None:
        rel = fx.write_shard(tmp_path, "keep-me", "tests/test_a.py::test_x")
        assert _derive(tmp_path, fx.make_plan(("tests/test_a.py", "Modify", "p"), (rel, "Modify", "p"))).gating == []
        kept = fx.make_plan(("tests/test_a.py", "Modify", "shards kept: keep-me"))
        assert _derive(tmp_path, kept).gating == []

    def test_unrelated_test_row_is_clean(self, tmp_path: Path) -> None:
        fx.write_shard(tmp_path, "keep-me", "tests/test_a.py::test_x")
        assert _derive(tmp_path, fx.make_plan(("tests/test_b.py", "Modify", "p"))).gating == []


class TestHeadroom:
    @pytest.mark.parametrize(("lines", "near"), [(94, False), (95, False), (96, True)])
    def test_near_cap_boundary_is_exactly_five_percent(self, tmp_path: Path, lines: int, near: bool) -> None:
        fx.write(tmp_path, "scripts/big.py", "x = 1\n" * lines)
        fx.write_yaml(tmp_path, "ontheloop/checks/sloc_budgets.yaml", {"budgets": {"scripts/big.py": 100}})
        result = _derive(tmp_path, fx.make_plan(("scripts/big.py", "Modify", "p")), report=True)
        assert ("NEAR_CAP" in result.advisory[0]) is near

    def test_prose_row_carries_the_ratchet_note(self, tmp_path: Path) -> None:
        fx.write(tmp_path, "AGENTS.md", "abc")
        fx.write_yaml(tmp_path, "ontheloop/checks/prose_budgets.yaml", {"S1": {"AGENTS.md": 3}})
        result = _derive(tmp_path, fx.make_plan(("AGENTS.md", "Modify", "p")), report=True)
        assert "NEAR_CAP" in result.advisory[0] and "ratchet" in result.advisory[0]

    def test_size_headroom_reports_bytes_for_contracts(self, tmp_path: Path) -> None:
        import subprocess  # noqa: PLC0415

        rel = "docs/contracts/fixture-bytes.yaml"
        fx.write(tmp_path, rel, "key: value\n" * 100)
        fx.git_commit(tmp_path, date="2020-01-01T00:00:00")
        fx.write(tmp_path, rel, "key: value\n" * 100 + "more: " + "x" * 3000 + "\n")
        fx.git_commit(tmp_path)
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=tmp_path, check=True)
        plan = fx.make_plan((rel, "Modify", "p"))
        line = _derive(tmp_path, plan, report=True).advisory[0]
        assert "B per effective line" in line and "of 49152 B" in line
        assert "30-day delta +3007 B" in line

    def test_size_headroom_byte_column_states_missing_history(self, tmp_path: Path) -> None:
        import subprocess  # noqa: PLC0415

        rel = "docs/contracts/fixture-bytes.yaml"
        fx.write(tmp_path, rel, "a: 1\n")
        fx.git_commit(tmp_path)
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=tmp_path, check=True)
        line = _derive(tmp_path, fx.make_plan((rel, "Modify", "p")), report=True).advisory[0]
        assert "30-day delta history unavailable" in line

    def test_size_headroom_byte_column_states_a_file_new_since_the_old_commit(self, tmp_path: Path) -> None:
        import subprocess  # noqa: PLC0415

        rel = "docs/contracts/fixture-bytes.yaml"
        fx.write(tmp_path, "docs/contracts/other.yaml", "a: 1\n")
        fx.git_commit(tmp_path, date="2020-01-01T00:00:00")
        fx.write(tmp_path, rel, "a: 1\n")
        fx.git_commit(tmp_path)
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=tmp_path, check=True)
        line = _derive(tmp_path, fx.make_plan((rel, "Modify", "p")), report=True).advisory[0]
        assert "30-day delta new" in line

    def test_size_headroom_byte_near_cap_names_the_relief_valves(self, tmp_path: Path) -> None:
        rel = "docs/contracts/fixture-bytes.yaml"
        fx.write(tmp_path, rel, "#" + "z" * 48000 + "\nkey: value\n")
        line = _derive(tmp_path, fx.make_plan((rel, "Modify", "p")), report=True).advisory[0]
        assert "NEAR_CAP" in line and "relief valves:" in line

    def test_unbuilt_plan_older_than_thirty_days_or_declared_is_not_named(self, tmp_path: Path) -> None:
        rows = [{"file": "scripts/a.py", "action": "Modify", "purpose": "p"}]
        fx.write_yaml(tmp_path, "docs/plans/PLAN-old.yaml", {"schema_version": 4, "scope": rows})
        fx.git_commit(tmp_path, date="2020-01-01T00:00:00")
        fx.write_yaml(tmp_path, "docs/plans/PLAN-new.yaml", {"schema_version": 4, "scope": rows})
        fx.write_yaml(
            tmp_path, "docs/plans/PLAN-done.yaml", {"schema_version": 4, "scope": rows, "implementation_declared": True}
        )
        fx.write_yaml(tmp_path, "docs/plans/PLAN-fixture.yaml", {"schema_version": 4, "scope": rows})
        fx.git_commit(tmp_path)
        plan = fx.make_plan(("scripts/a.py", "Modify", "p"), plan_path="docs/plans/PLAN-fixture.yaml")
        lines = _derive(tmp_path, plan, report=True).advisory
        assert [x for x in lines if "unbuilt" in x] == [
            "docs/plans/PLAN-new.yaml (unbuilt) also scopes scripts/a.py; whichever builds second rebases"
        ]


class TestFrozenCompanions:
    def test_frozen_companion_is_named(self, tmp_path: Path) -> None:
        fx.write_contract(
            tmp_path, frozen=[{"source": "scripts/session/preflight.py", "test": "tests/t.py", "breaks_when": "a key moves"}]
        )
        plan = fx.make_plan(("scripts/session/preflight.py", "Modify", "p"), ("scripts/other.py", "Modify", "p"))
        lines = plan_lint.derive(plan, tmp_path, report=True).advisory
        assert [x for x in lines if "tests/t.py" in x] == ["scripts/session/preflight.py: tests/t.py breaks when a key moves"]


class TestAcceptanceRunner:
    def _ctx(self, tmp_path: Path, recs: list[str]) -> plan_lint.Ctx:
        return plan_lint.Ctx({"bundled_recommendations": recs}, [], tmp_path, [], True)

    def test_returns_the_childs_printed_lines(self) -> None:
        ctx = self._ctx(current().project_root, ["rec-1", "rec-2"])
        assert plan_lint._acceptance_lines(ctx, "tests.fixtures.plan_lint_fixtures") == [
            "rec-1: fixture line",
            "rec-2: fixture line",
        ]

    def test_non_zero_exit_and_timeout_are_unreachable(self) -> None:
        ctx = self._ctx(current().project_root, ["FAIL"])
        assert plan_lint._acceptance_lines(ctx, "tests.fixtures.plan_lint_fixtures")[0].startswith("UNREACHABLE")
        slow = self._ctx(current().project_root, ["SLEEP"])
        with patch.object(plan_lint, "_ACCEPTANCE_TIMEOUT_S", 1):
            assert plan_lint._acceptance_lines(slow, "tests.fixtures.plan_lint_fixtures")[0].startswith("UNREACHABLE")

    def test_spawns_nothing_without_bundled_recs(self, tmp_path: Path) -> None:
        with patch("subprocess.run", side_effect=AssertionError("spawned")):
            assert plan_lint._acceptance_lines(self._ctx(tmp_path, [])) == []


def test_report_false_runs_no_advisory_row(tmp_path: Path) -> None:
    fx.write(tmp_path, "scripts/big.py", "x = 1\n")
    with patch("subprocess.run", side_effect=AssertionError("ran")):
        assert (
            _derive(tmp_path, fx.make_plan(("scripts/big.py", "Modify", "p"), bundled_recommendations=["rec-1"])).advisory
            == []
        )


def test_undeclared_reach_never_builds_the_full_graph(tmp_path: Path) -> None:
    fx.write_closure_repo(tmp_path)
    with patch("scripts.dependency_graph.build_graph", side_effect=AssertionError("built")):
        result = _derive(tmp_path, fx.make_plan((_MODULE, "Modify", "p")), report=True)
    assert any("validate_thing" in line for line in result.advisory)


_SRC = "scripts/checks/misc/widget.py"
_HOME = "tests/checks/misc/test_widget.py"
_OTHER = "tests/roadmap/plan_lint/test_other.py"


def _coverage(root: Path, plan: dict) -> list[str]:
    return [g for g in _derive(root, plan, homes=False).gating if "coverage home" in g]


def _coverage_repo(root: Path, *, home: bool = True) -> None:
    fx.write(root, _SRC, "def widget():\n    pass\n")
    if home:
        fx.write(root, _HOME, "def test_widget():\n    pass\n")


def test_modified_source_without_mirror_test_in_scope_is_flagged(tmp_path: Path) -> None:
    _coverage_repo(tmp_path)
    lines = _coverage(tmp_path, fx.coverage_plan(_SRC, _OTHER + "::test_x"))
    assert len(lines) == 1 and lines[0].startswith("coverage home unscoped:") and _SRC in lines[0] and _HOME in lines[0]


class TestCoverageHome:
    def test_obligation_selector_outside_the_home_is_flagged(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        lines = _coverage(tmp_path, fx.coverage_plan(_SRC, _OTHER + "::TestX::test_y"))
        assert len(lines) == 1 and _OTHER in lines[0]

    def test_created_mirror_test_is_the_home_when_the_flat_home_is_absent(self, tmp_path: Path) -> None:
        source, mirror = "src/lambdas/zz_fixture/search.py", "tests/lambdas/zz_fixture/test_search.py"
        fx.write(tmp_path, source, "X = 1\n")
        plan = fx.coverage_plan(source, mirror + "::test_x", (mirror, "Create", "p"), action="Create")
        assert _coverage(tmp_path, plan) == []

    def test_home_in_scope_discharges(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        assert _coverage(tmp_path, fx.coverage_plan(_SRC, _OTHER, (_HOME, "Modify", "p"))) == []

    def test_package_home_with_a_row_under_it_discharges(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        pkg = "tests/checks/misc/pkg"
        with patch("scripts.test_coverage_checker.map_source_to_test", return_value=tmp_path / pkg):
            plan = fx.coverage_plan(_SRC, _OTHER, (f"{pkg}/test_a.py", "Modify", "p"))
            fx.write(tmp_path, f"{pkg}/test_a.py", "")
            with patch("scripts.test_coverage_checker.ROOT", tmp_path):
                assert [g for g in _derive(tmp_path, plan).gating if "coverage home" in g] == []
                bare = fx.coverage_plan(_SRC, _OTHER)
                assert len([g for g in _derive(tmp_path, bare).gating if "unscoped" in g]) == 1

    def test_kept_line_discharges(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        plan = fx.coverage_plan(_SRC, _OTHER, context=[f"{_HOME}\nkept: existing tests reach the lines"])
        assert _coverage(tmp_path, plan) == []

    def test_selector_or_command_in_the_home_is_clean(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        assert _coverage(tmp_path, fx.coverage_plan(_SRC, _HOME + "::test_widget")) == []
        plan = fx.coverage_plan(_SRC, "")
        plan["test_obligations"][0]["command"] = f"pytest {_HOME} -q"
        assert _coverage(tmp_path, plan) == []

    def test_manifest_with_no_def_is_exempt(self, tmp_path: Path) -> None:
        source = "scripts/checks/roadmap/_manifest.py"
        fx.write(tmp_path, source, "ENTRIES = ()\n")
        fx.write(tmp_path, "tests/checks/roadmap/test__manifest.py", "")
        assert _coverage(tmp_path, fx.coverage_plan(source, _OTHER)) == []
        fx.write(tmp_path, source, "def f():\n    pass\n")
        assert len(_coverage(tmp_path, fx.coverage_plan(source, _OTHER))) == 1

    def test_obligation_with_no_test_path_or_unmapped_source_yields_nothing(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        assert _coverage(tmp_path, fx.coverage_plan(_SRC, "bin/venv-python -m x")) == []
        fx.write(tmp_path, "scripts/ops_portal/thing.py", "X = 1\n")
        assert _coverage(tmp_path, fx.coverage_plan("scripts/ops_portal/thing.py", _OTHER)) == []

    def test_malformed_obligations_are_skipped(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        plan = fx.coverage_plan(_SRC, _OTHER)
        for bad in ("nope", [None, "x", {"source": 3}, {"source": _SRC, "test_selector": 4, "command": ["a"]}]):
            plan["test_obligations"] = bad
            assert _coverage(tmp_path, plan) == []

    def test_modify_row_with_missing_home_is_flagged(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path, home=False)
        lines = _coverage(tmp_path, fx.coverage_plan(_SRC, _HOME))
        assert len(lines) == 1 and lines[0].startswith("coverage home missing:") and _HOME in lines[0]

    def test_create_row_source_not_on_disk(self, tmp_path: Path) -> None:
        plan = fx.coverage_plan(_SRC, _HOME, action="Create")
        lines = _coverage(tmp_path, plan)
        assert len(lines) == 1 and lines[0].startswith("coverage home missing:")
        plan = fx.coverage_plan(_SRC, _HOME, (_HOME, "Create", "p"), action="Create")
        assert _coverage(tmp_path, plan) == []

    def test_existing_home_clears_missing(self, tmp_path: Path) -> None:
        _coverage_repo(tmp_path)
        assert _coverage(tmp_path, fx.coverage_plan(_SRC, _HOME)) == []


_AD90_ID = "graduation-sources-route-to-test-packages"
_AD90_SHARD = f"{fx.SHARD_DIR}/{_AD90_ID}.yaml"
_AD90_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "plan_lint_ad90ac3a_plan.yaml"


def _ad90_plan() -> dict:
    import yaml

    return yaml.safe_load(_AD90_FIXTURE.read_text(encoding="utf-8"))


def _walk(root: Path, plan: dict, *, data_only: bool = False) -> list[str]:
    fx.write_contract(root)
    result = plan_lint.derive(plan, root, data_only=data_only)
    return [g for g in result.gating if "graduation walk" in g]


def _walk_plan(*steps: dict) -> dict:
    graduate = {"step": 1, "command": "x", "graduation": "graduate", "graduation_check_id": "my-shard"}
    return fx.make_plan(("scripts/a.py", "Modify", "p"), verification_plan=[graduate, *steps])


def test_premerge_step_asserting_walk_written_shard_is_flagged(tmp_path: Path) -> None:
    lines = _walk(tmp_path, _ad90_plan())
    assert len(lines) == 2
    assert lines[0].startswith("verification_plan step 3 ") and lines[1].startswith("verification_plan step 5 ")
    assert all(_AD90_ID in line and "scope as Create" in line and "after_merge true" in line for line in lines)


def test_data_only_derive_evaluates_premerge_walk_shard(tmp_path: Path) -> None:
    from scripts.roadmap.plan_lint import _DATA_ONLY_ROWS, _DISPATCH

    assert "premerge_walk_shard" in _DISPATCH and "premerge_walk_shard" in _DATA_ONLY_ROWS
    fx.write_contract(tmp_path)
    result = plan_lint.derive(_ad90_plan(), tmp_path, data_only=True)
    assert not any(a.startswith("premerge_walk_shard:") for a in result.advisory)
    assert len([g for g in result.gating if "graduation walk" in g]) == 2


def test_real_contract_premerge_walk_shard_row_is_gating() -> None:
    from scripts.roadmap.plan_lint._rows import load_rows

    rows, error = load_rows(current().project_root / "docs/contracts/plan-obligations.yaml")
    assert error is None and rows["premerge_walk_shard"]["gating"] is True


class TestPremergeWalkShard:
    def test_shard_on_base_exits(self, tmp_path: Path) -> None:
        fx.write(tmp_path, _AD90_SHARD, "check_id: x\n")
        assert _walk(tmp_path, _ad90_plan()) == []

    def test_deprecated_shard_does_not_count(self, tmp_path: Path) -> None:
        fx.write(tmp_path, f"{fx.SHARD_DIR}/deprecated/{_AD90_ID}.yaml", "check_id: x\n")
        assert len(_walk(tmp_path, _ad90_plan())) == 2

    def test_create_row_in_scope_exits(self, tmp_path: Path) -> None:
        plan = _ad90_plan()
        plan["scope"].append({"file": _AD90_SHARD, "action": "Create", "purpose": "p"})
        assert _walk(tmp_path, plan) == []

    def test_after_merge_steps_exit(self, tmp_path: Path) -> None:
        plan = _ad90_plan()
        for step in plan["verification_plan"]:
            if step["step"] in (3, 5):
                step.update(phase="post-deploy", after_merge=True, after_merge_reason="r")
        assert _walk(tmp_path, plan) == []

    @pytest.mark.parametrize(
        "command",
        [
            "approved_text verify --slug my-shard",
            "test -f ontheloop/verification_registry/entries/my-shard.yaml",
            "admitted: my-shard-2",
        ],
    )
    def test_non_matches_give_no_line(self, tmp_path: Path, command: str) -> None:
        assert _walk(tmp_path, _walk_plan({"step": 2, "command": command})) == []

    def test_admitted_prefix_and_load_entries_quoted_forms_match(self, tmp_path: Path) -> None:
        plan = _walk_plan(
            {"step": 2, "command": "grep -F 'admitted: my-shard' log"},
            {"step": 3, "command": "x", "expected_literals": ["admitted: my-shard"]},
            {"step": 4, "command": "python -c \"load_entries(); e['my-shard']\""},
            {"step": 5, "command": "load_entries my-shard-2 'my-shard_v2'"},
        )
        assert [g.split()[2] for g in _walk(tmp_path, plan)] == ["2", "3", "4"]

    def test_graduating_step_itself_gives_no_line(self, tmp_path: Path) -> None:
        plan = _walk_plan()
        plan["verification_plan"][0]["command"] = "grep 'admitted: my-shard' x"
        assert _walk(tmp_path, plan) == []

    @pytest.mark.parametrize(
        "vp",
        [
            None,
            "text",
            [None, "s", 3],
            [{"step": 1, "graduation": "graduate", "graduation_check_id": 5}],
            [
                {"step": 1, "graduation": "graduate", "graduation_check_id": "a"},
                {"command": 7, "expected_literals": "s"},
                {"command": "x", "expected_literals": [1, None]},
            ],
        ],
    )
    def test_malformed_input_gives_no_line_and_never_raises(self, tmp_path: Path, vp: object) -> None:
        plan = fx.make_plan(("scripts/a.py", "Modify", "p"), verification_plan=vp)
        fx.write_contract(tmp_path)
        result = plan_lint.derive(plan, tmp_path)
        assert not [g for g in result.gating if "graduation walk" in g or "raised" in g]
