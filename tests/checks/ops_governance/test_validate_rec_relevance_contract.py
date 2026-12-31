"""Tests for validate_rec_relevance_contract() -- T3.8 enum-drift guard."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts.checks import registry
from scripts.checks.ops_governance.validate_rec_relevance_contract import validate_rec_relevance_contract
from scripts.paths import use_project
from tests.fixtures.project_root import project_file_rel


@contextmanager
def _release(root: Path) -> Iterator[None]:
    """Give the check root's contract files as the release's own, in a project rooted there."""
    marker = root / project_file_rel()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("schema_version: 1\n", encoding="utf-8")
    with use_project(root), patch("scripts.paths.contract_schema", lambda name: root / "docs" / "contracts" / name):
        yield


class TestValidateRecRelevanceContract:
    """Tests for validate_rec_relevance_contract() -- T3.8 enum-drift guard."""

    def test_passes_on_live_contract(self) -> None:
        """The live recommendation-relevance.yaml passes the guard (no drift)."""
        failed: list[str] = []
        validate_rec_relevance_contract(failed)
        assert not failed, f"unexpected failures: {failed}"

    def test_fails_when_contract_missing(self, tmp_path: Path) -> None:
        """Missing contract file -> failure appended."""
        failed: list[str] = []
        with _release(tmp_path):
            (tmp_path / "docs" / "contracts").mkdir(parents=True)
            validate_rec_relevance_contract(failed)
        assert any("not found" in f for f in failed)

    def test_fails_when_contract_unparseable(self, tmp_path: Path) -> None:
        """Unparseable YAML -> failure appended."""
        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        (tmp_path / "docs" / "contracts" / "recommendation-relevance.yaml").write_text(": invalid: [yaml", encoding="utf-8")
        failed: list[str] = []
        with _release(tmp_path):
            validate_rec_relevance_contract(failed)
        assert any("parse error" in f for f in failed)

    def test_fails_when_contract_declares_columns(self, tmp_path: Path) -> None:
        """Contract with 'columns' key -> Decision 84 violation."""

        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        contract = {"verdicts": ["relevant", "unknown"], "columns": {"foo": "bar"}}
        (tmp_path / "docs" / "contracts" / "recommendation-relevance.yaml").write_text(yaml.dump(contract), encoding="utf-8")
        failed: list[str] = []
        with _release(tmp_path):
            validate_rec_relevance_contract(failed)
        assert any("Decision 84" in f or "columns" in f for f in failed)

    def test_fails_when_verdict_enum_drifts(self, tmp_path: Path) -> None:
        """Contract verdicts != RELEVANCE_VERDICTS -> drift failure."""

        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        contract = {"verdicts": ["relevant", "satisfied", "unknown"]}  # missing 5 verdicts
        (tmp_path / "docs" / "contracts" / "recommendation-relevance.yaml").write_text(yaml.dump(contract), encoding="utf-8")
        failed: list[str] = []
        with _release(tmp_path):
            validate_rec_relevance_contract(failed)
        assert any("drift" in f for f in failed)

    def test_fails_when_verdicts_empty(self, tmp_path: Path) -> None:
        """Contract with empty verdicts -> failure."""

        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        contract = {"verdicts": []}
        (tmp_path / "docs" / "contracts" / "recommendation-relevance.yaml").write_text(yaml.dump(contract), encoding="utf-8")
        failed: list[str] = []
        with _release(tmp_path):
            validate_rec_relevance_contract(failed)
        assert failed


class TestRecRelevanceContractResidualBranches:
    """The two residual arms no existing test reaches."""

    @staticmethod
    def _write_contract(tmp_path: Path, body: str) -> None:
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "recommendation-relevance.yaml").write_text(body, encoding="utf-8")

    @staticmethod
    def _run(tmp_path: Path) -> list[str]:
        failed: list[str] = []
        with _release(tmp_path):
            validate_rec_relevance_contract(failed)
        return failed

    def test_sequence_contract_appends_the_not_a_mapping_failure(self, tmp_path: Path) -> None:
        """A contract that parses cleanly to a LIST is reported as not-a-mapping."""
        self._write_contract(tmp_path, "- relevant\n- unknown\n")
        assert self._run(tmp_path) == ["rec-relevance contract: not a YAML mapping"]

    def test_unimportable_evaluator_appends_the_import_failure(self, tmp_path: Path) -> None:
        """An unimportable scripts.rec_relevance is reported, not silently passed over."""
        self._write_contract(tmp_path, "verdicts:\n  - relevant\n")
        with patch.dict(sys.modules, {"scripts.rec_relevance": None}):
            failed = self._run(tmp_path)
        assert len(failed) == 1, f"Expected exactly one failure but got: {failed}"
        assert failed[0].startswith("rec-relevance contract: cannot import scripts.rec_relevance: ")


def _declared(tmp_path: Path, body: str) -> tuple[list[str], registry._Declaration | None]:
    contracts_dir = tmp_path / "docs" / "contracts"
    contracts_dir.mkdir(parents=True, exist_ok=True)
    (contracts_dir / "recommendation-relevance.yaml").write_text(body, encoding="utf-8")
    registry.pop_declaration()
    failed: list[str] = []
    with _release(tmp_path):
        validate_rec_relevance_contract(failed)
    return failed, registry.pop_declaration()


class TestExaminedDeclaration:
    """Decision 170: the check declares examined over the union of the compared verdict sets."""

    def test_matching_enum_declares_examined_over_every_verdict(self, tmp_path: Path) -> None:
        from scripts.rec_relevance import RELEVANCE_VERDICTS

        failed, decl = _declared(tmp_path, yaml.dump({"verdicts": sorted(RELEVANCE_VERDICTS)}))
        assert failed == []
        assert decl is not None
        assert (decl.kind, decl.count, decl.unit) == ("examined", len(RELEVANCE_VERDICTS), "verdicts")
        outcome = registry.build_outcome("validate_rec_relevance_contract", "check", decl, appended_to_failed=False)
        assert outcome.status == "enforced"

    def test_drifted_enum_counts_the_union_of_both_sides(self, tmp_path: Path) -> None:
        from scripts.rec_relevance import RELEVANCE_VERDICTS

        failed, decl = _declared(tmp_path, yaml.dump({"verdicts": ["relevant", "not_a_real_verdict"]}))
        assert len(failed) == 1
        assert decl is not None
        assert (decl.kind, decl.count, decl.unit) == ("examined", len(RELEVANCE_VERDICTS) + 1, "verdicts")
        outcome = registry.build_outcome("validate_rec_relevance_contract", "check", decl, appended_to_failed=True)
        assert outcome.status == "failed"

    def test_live_contract_declares_every_live_verdict(self) -> None:
        from scripts.checks._common import ROOT
        from scripts.rec_relevance import RELEVANCE_VERDICTS

        live = yaml.safe_load((ROOT / "docs" / "contracts" / "recommendation-relevance.yaml").read_text(encoding="utf-8"))
        registry.pop_declaration()
        failed: list[str] = []
        validate_rec_relevance_contract(failed)
        decl = registry.pop_declaration()
        assert failed == []
        assert decl is not None
        assert decl.kind == "examined"
        assert decl.count == len(set(live["verdicts"]) | set(RELEVANCE_VERDICTS)) > 0

    def test_failure_before_the_comparison_declares_nothing(self, tmp_path: Path) -> None:
        failed, decl = _declared(tmp_path, yaml.dump({"verdicts": []}))
        assert failed == ["rec-relevance contract: missing or empty 'verdicts' list"]
        assert decl is None
