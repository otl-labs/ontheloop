"""warn_period_probe and its CLI route: rows and the reader are injected."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from scripts.ops_portal import ci_rca_runtime, cli, warn_period_probe

SINCE = "2026-01-01"


def _row(ctx: object = None, **over: object) -> dict:
    row: dict = {"id": "rec-9", "source": "ci_rca", "created_timestamp": "2026-07-01"}
    if ctx is not None:
        row["context_v2_json"] = json.dumps(ctx)
    return {**row, **over}


def _probe(rows: list[dict]) -> int:
    return warn_period_probe.assert_conformant("rec-9", SINCE, None, rows=rows)


def _conformant():
    return patch.object(ci_rca_runtime, "_validate_ci_rca_context_v2", return_value=[])


class TestAssertConformant:
    def test_conformant_parent_is_clear(self) -> None:
        with _conformant():
            assert _probe([_row({"preventive_action": "x" * 80})]) == 0

    def test_legacy_parent_is_clear(self) -> None:
        assert _probe([_row()]) == 0

    def test_non_conformant_parent_is_not_clear(self) -> None:
        assert _probe([_row({"schema_version": 2})]) == 1

    @pytest.mark.parametrize("rows", [[], [_row(source="manual")], [_row(id="rec-8")]])
    def test_missing_or_foreign_parent_is_unmeasurable(self, rows: list[dict]) -> None:
        assert _probe(rows) == 2

    def test_parent_before_since_is_unmeasurable(self) -> None:
        assert _probe([_row(created_timestamp="2025-01-01")]) == 2

    def test_reader_error_is_unmeasurable(self) -> None:
        with patch.object(warn_period_probe, "make_reader", side_effect=RuntimeError("down")):
            assert warn_period_probe.assert_conformant("rec-9", SINCE, None) == 2

    def test_report_and_probe_share_the_classifier(self) -> None:
        with patch.object(ci_rca_runtime, "classify_ci_rca_row", return_value=("non_conformant", ["x"])):
            report = ci_rca_runtime.back_validate_ci_rca(cache_rows=[_row({})], since=SINCE)
        assert [e["failing_checks"] for e in report["non_conformant"]] == [["x"]]
        assert warn_period_probe.classify_ci_rca_row is ci_rca_runtime.classify_ci_rca_row

    @pytest.mark.parametrize(
        ("rows", "code"),
        [([_row({"schema_version": 2}, id="rec-9")], 0), ([_row({"schema_version": 2})], 1), ([], 2)],
        ids=["conformant", "non-conformant", "missing"],
    )
    def test_cli_returns_the_probe_exit_code(self, rows: list[dict], code: int) -> None:
        with (
            patch.object(ci_rca_runtime, "_validate_ci_rca_context_v2", return_value=[] if code == 0 else ["x"]),
            patch.object(warn_period_probe, "make_reader"),
            patch.object(warn_period_probe, "fetch_recs_by_ids", return_value=(rows, [])),
        ):
            assert cli.main(["--back-validate", "--assert-conformant", "rec-9"]) == code

    def test_refused_with_refile_audit(self) -> None:
        assert cli.main(["--back-validate", "--assert-conformant", "rec-9", "--refile-audit"]) == 2

    def test_refused_with_json(self) -> None:
        assert cli.main(["--back-validate", "--assert-conformant", "rec-9", "--json"]) == 2

    def test_refile_acceptance_is_the_registered_probe(self) -> None:
        from scripts.ops_portal.acceptance_lint import registered_probe

        with patch("scripts.ops_data_portal.file_rec", return_value="rec-1") as filed:
            ci_rca_runtime.back_validate_ci_rca(cache_rows=[_row({"schema_version": 2})], since=SINCE, refile_audit=True)
        assert (
            filed.call_args.args[0]["acceptance"]
            == f"{registered_probe('ci_rca_warn_period_audit', '--assert-conformant')} rec-9"
        )
