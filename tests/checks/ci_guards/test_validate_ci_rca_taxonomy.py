"""Tests for validate_ci_rca_taxonomy (wired into both --pre and run_python_checks)."""

from pathlib import Path

import pytest

from scripts.checks._common import ROOT
from scripts.checks.ci_guards.validate_ci_rca_taxonomy import validate_ci_rca_taxonomy
from scripts.paths import resolve
from tests.fixtures.project_root import make_fixture_project


class TestValidateCiRcaTaxonomy:
    """Tests for validate_ci_rca_taxonomy (wired into both --pre and run_python_checks)."""

    def test_complete_map_passes(self) -> None:
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert not failed, f"Expected no failures, got: {failed}"

    def test_missing_workflow_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.ci_rca.taxonomy as taxonomy_mod  # noqa: I001

        incomplete_taxonomy = {
            "schema_version": 1,
            "taxonomy_version": 1,
            "function_to_category": {},
            "log_pattern_to_category": [],
            "workflows": {"CI": {"tier": "CI", "ci_rca": "watched", "owner": "platform", "rationale": "test fixture"}},
        }
        taxonomy_mod._TAXONOMY_CACHE = None
        monkeypatch.setattr(taxonomy_mod, "load_parts", lambda *a, **k: (incomplete_taxonomy, {}))
        try:
            from scripts.ci_rca.taxonomy import enumerate_workflow_names

            workflows_dir = ROOT / ".github" / "workflows"
            actual_names = enumerate_workflow_names(workflows_dir)
            missing = [n for n in actual_names if n != "CI"]
            if not missing:
                pytest.skip("All workflows happen to be in the minimal map")

            failed: list[str] = []
            validate_ci_rca_taxonomy(failed)
            assert any("absent from workflows" in f for f in failed), (
                f"Expected taxonomy failure for missing workflows, got: {failed}"
            )
        finally:
            taxonomy_mod._TAXONOMY_CACHE = None

    def test_registry_totality_guard_fails_on_unmapped_registered_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Mutation-proves the registry-totality assertion can actually fail: a registered check
        absent from function_to_category (Priority-0 attribution precondition) must fail the
        guard, not silently pass."""
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject
        from scripts.checks.registry import Check

        real_all_checks = subject.registry.all_checks

        def _mutated() -> dict:
            checks = real_all_checks()
            checks["validate_totally_fake_unregistered_check"] = Check(name="validate_totally_fake_unregistered_check")
            return checks

        monkeypatch.setattr(subject.registry, "all_checks", _mutated)
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert any(
            "validate_totally_fake_unregistered_check" in f and "absent from function_to_category" in f for f in failed
        ), f"Expected registry-totality failure, got: {failed}"

    def test_evidence_insufficient_sentinel_is_exempt_from_dead_enum_branch_check(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """evidence_insufficient is declared in failure_categories but never appears in
        function_to_category/step_name_to_category/log_pattern_to_category (it is emitted at
        the classify_failure/classify_failures call sites, never via a map entry) -- the
        hardcoded code-level sentinel exemption (beside "unknown") must keep this from tripping
        the reverse dead-enum-branch check."""
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject

        synthetic = {
            "schema_version": 1,
            "taxonomy_version": 1,
            "failure_categories": ["sloc_violation", "unknown", "evidence_insufficient"],
            "function_to_category": {"validate_sloc_limits": "sloc_violation"},
            "step_name_to_category": {},
            "log_pattern_to_category": [],
            "workflows": {},
        }
        monkeypatch.setattr(subject.registry, "all_checks", lambda: {"validate_sloc_limits": object()})
        monkeypatch.setattr("scripts.ci_rca.taxonomy.enumerate_workflow_names", list)
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_taxonomy", lambda: synthetic)
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert not failed, f"Expected no failures (sentinel exemption), got: {failed}"

    def test_missing_failure_categories_key_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject

        synthetic = {
            "schema_version": 1,
            "taxonomy_version": 1,
            "function_to_category": {"validate_sloc_limits": "sloc_violation"},
            "step_name_to_category": {},
            "log_pattern_to_category": [],
            "workflows": {},
        }
        monkeypatch.setattr(subject.registry, "all_checks", lambda: {"validate_sloc_limits": object()})
        monkeypatch.setattr("scripts.ci_rca.taxonomy.enumerate_workflow_names", list)
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_taxonomy", lambda: synthetic)
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert any("missing top-level 'failure_categories:' list" in f for f in failed), failed

    def test_used_category_absent_from_failure_categories_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject

        synthetic = {
            "schema_version": 1,
            "taxonomy_version": 1,
            "failure_categories": ["unknown", "evidence_insufficient"],
            "function_to_category": {"validate_sloc_limits": "sloc_violation"},
            "step_name_to_category": {},
            "log_pattern_to_category": [],
            "workflows": {},
        }
        monkeypatch.setattr(subject.registry, "all_checks", lambda: {"validate_sloc_limits": object()})
        monkeypatch.setattr("scripts.ci_rca.taxonomy.enumerate_workflow_names", list)
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_taxonomy", lambda: synthetic)
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert any("sloc_violation" in f and "used in taxonomy maps but absent" in f for f in failed), failed

    def test_declared_category_unclassifiable_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject

        synthetic = {
            "schema_version": 1,
            "taxonomy_version": 1,
            "failure_categories": ["sloc_violation", "unknown", "evidence_insufficient", "orphaned_category"],
            "function_to_category": {"validate_sloc_limits": "sloc_violation"},
            "step_name_to_category": {},
            "log_pattern_to_category": [],
            "workflows": {},
        }
        monkeypatch.setattr(subject.registry, "all_checks", lambda: {"validate_sloc_limits": object()})
        monkeypatch.setattr("scripts.ci_rca.taxonomy.enumerate_workflow_names", list)
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_taxonomy", lambda: synthetic)
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert any("orphaned_category" in f and "absent from all classifier maps" in f for f in failed), failed

    def test_taxonomy_file_missing_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.ci_rca.taxonomy as taxonomy_mod

        def _missing(*args: object, **kwargs: object) -> tuple[dict, dict]:
            raise FileNotFoundError(f"Taxonomy file not found: {tmp_path / 'nonexistent.yaml'}")

        taxonomy_mod._TAXONOMY_CACHE = None
        monkeypatch.setattr(taxonomy_mod, "load_parts", _missing)
        try:
            failed: list[str] = []
            validate_ci_rca_taxonomy(failed)
            assert any("CI-RCA taxonomy" in f for f in failed), f"Expected taxonomy error, got: {failed}"
        finally:
            taxonomy_mod._TAXONOMY_CACHE = None

    def test_partition_of_the_real_tree_is_green(self) -> None:
        from scripts.checks.ci_guards.validate_ci_rca_taxonomy import _partition_findings

        findings, rows = _partition_findings()
        assert findings == []
        assert rows > 0

    def test_the_shipped_part_is_named_by_its_role_row(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.checks.ci_guards.validate_ci_rca_taxonomy import _part_names

        tables = tmp_path / "tables"
        tables.mkdir()
        for name in ("files.yaml", "roles.yaml"):
            text = (ROOT / "packages/ontheloop-py/src/ontheloop/paths" / name).read_text(encoding="utf-8")
            (tables / name).write_text(text.replace("config/ci_rca/taxonomy.yaml", "elsewhere/t.yaml"), encoding="utf-8")
        paths = resolve(make_fixture_project(tmp_path), env={}, release_root=tmp_path / "release", tables=tables)
        monkeypatch.setattr("scripts.paths.roles.current", lambda: paths)
        assert _part_names() == ("elsewhere/t.yaml", "ontheloop/ci_rca/taxonomy.yaml")

    def test_repository_only_row_in_the_shipped_part_is_red(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.checks.ci_guards.validate_ci_rca_taxonomy import _partition_findings
        from scripts.ci_rca.taxonomy import load_parts

        shipped, instance = load_parts()
        moved = "validate_ci_rca_adjudication"
        assert moved in instance["function_to_category"]
        shipped = {**shipped, "function_to_category": {**shipped["function_to_category"], moved: "schema_drift"}}
        instance = {
            **instance,
            "function_to_category": {k: v for k, v in instance["function_to_category"].items() if k != moved},
        }
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_parts", lambda *a, **k: (shipped, instance))
        findings, _ = _partition_findings()
        assert len(findings) == 1 and moved in findings[0] and "ontheloop/ci_rca/taxonomy.yaml" in findings[0]

    def test_shipping_row_in_the_instance_part_is_red(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.checks.ci_guards.validate_ci_rca_taxonomy import _partition_findings
        from scripts.ci_rca.taxonomy import load_parts

        shipped, instance = load_parts()
        moved = "validate_sloc_limits"
        assert moved in shipped["function_to_category"]
        instance = {**instance, "function_to_category": {**instance["function_to_category"], moved: "sloc_violation"}}
        shipped = {**shipped, "function_to_category": {k: v for k, v in shipped["function_to_category"].items() if k != moved}}
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_parts", lambda *a, **k: (shipped, instance))
        findings, _ = _partition_findings()
        assert len(findings) == 1 and moved in findings[0] and "config/ci_rca/taxonomy.yaml" in findings[0]

    def test_unregistered_row_is_a_finding_not_a_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.checks.ci_guards.validate_ci_rca_taxonomy import _partition_findings

        monkeypatch.setattr(
            "scripts.ci_rca.taxonomy.load_parts",
            lambda *a, **k: ({"function_to_category": {"validate_not_a_real_check": "unknown"}}, {}),
        )
        findings, rows = _partition_findings()
        assert rows == 1 and "validate_not_a_real_check" in findings[0] and "no registered check" in findings[0]

    def test_unreadable_part_is_a_finding_not_a_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.checks.ci_guards.validate_ci_rca_taxonomy import _partition_findings

        def _bad(*args: object, **kwargs: object) -> tuple[dict, dict]:
            raise ValueError("not a mapping")

        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_parts", _bad)
        findings, rows = _partition_findings()
        assert rows == 0 and "unreadable" in findings[0]

    def test_unreadable_release_table_is_a_finding_not_a_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject

        def _bad(*args: object, **kwargs: object) -> None:
            raise ValueError("bad table")

        monkeypatch.setattr(subject.release_table, "load", _bad)
        findings, rows = subject._partition_findings()
        assert rows == 0 and "release-classification.yaml is unreadable" in findings[0]

    def test_unresolvable_check_module_is_a_finding_not_a_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject

        def _boom(name: str) -> None:
            raise ImportError("no module")

        monkeypatch.setattr(subject.registry, "resolve", _boom)
        monkeypatch.setattr(
            "scripts.ci_rca.taxonomy.load_parts", lambda *a, **k: ({"function_to_category": {"validate_sloc_limits": "x"}}, {})
        )
        findings, _ = subject._partition_findings()
        assert len(findings) == 1 and "cannot be resolved: ImportError" in findings[0]

    def test_a_misplaced_row_fails_the_whole_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.ci_rca.taxonomy import load_parts

        shipped, instance = load_parts()
        moved = "validate_sloc_limits"
        instance = {**instance, "function_to_category": {**instance["function_to_category"], moved: "sloc_violation"}}
        shipped = {**shipped, "function_to_category": {k: v for k, v in shipped["function_to_category"].items() if k != moved}}
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_parts", lambda *a, **k: (shipped, instance))
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        assert any(moved in f and "belongs in" in f for f in failed), failed

    def test_success_exit_declares_examined_taxonomy_subjects(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Decision 170: the success exit declares workflows + registered checks + declared
        failure_categories examined, so the run records enforced rather than undeclared."""
        import scripts.checks.ci_guards.validate_ci_rca_taxonomy as subject
        from scripts.checks import registry

        synthetic = {
            "schema_version": 1,
            "taxonomy_version": 1,
            "failure_categories": ["sloc_violation", "unknown", "evidence_insufficient"],
            "function_to_category": {"validate_sloc_limits": "sloc_violation"},
            "step_name_to_category": {},
            "log_pattern_to_category": [],
            "workflows": {"CI": {"tier": "CI"}, "Deploy": {"tier": "CD"}},
        }
        monkeypatch.setattr(subject.registry, "all_checks", lambda: {"validate_sloc_limits": object()})
        monkeypatch.setattr("scripts.ci_rca.taxonomy.enumerate_workflow_names", lambda: ["CI", "Deploy"])
        monkeypatch.setattr("scripts.ci_rca.taxonomy.load_taxonomy", lambda: synthetic)
        monkeypatch.setattr(
            "scripts.ci_rca.taxonomy.load_parts",
            lambda *a, **k: ({"function_to_category": synthetic["function_to_category"]}, {}),
        )
        registry.pop_declaration()
        failed: list[str] = []
        validate_ci_rca_taxonomy(failed)
        declaration = registry.pop_declaration()
        assert not failed, failed
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 2 + 1 + 3 + 1, "taxonomy_subjects")
