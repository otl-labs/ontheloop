"""MIRROR for src/lambdas/ducklake_maintenance/_shared.py (Decision 204,
PLAN-ducklake-partition-layout-remediation).

Mirror test for _shared.py -- identifier and data_path guards, 100% line coverage.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from src.common.catalog_dr import CatalogDrError
from src.common.ducklake_runtime import DuckLakeRuntimeError
from src.lambdas.ducklake_maintenance import _shared

pytestmark = pytest.mark.unit


def test_extension_directory_is_a_string_constant():
    assert isinstance(_shared.EXTENSION_DIRECTORY, str)


def test_require_identifier_accepts_bare_identifier():
    assert _shared._require_identifier("ducklake_ops") == "ducklake_ops"
    assert _shared._require_identifier("_leading_underscore") == "_leading_underscore"


@pytest.mark.parametrize("bad", ["ducklake ops", "ducklake-ops", "1leading_digit", "", None, 42, "ducklake;drop table x"])
def test_require_identifier_rejects_non_identifier(bad):
    with pytest.raises(DuckLakeRuntimeError, match="invalid SQL identifier"):
        _shared._require_identifier(bad)


def test_the_scratch_catalogues_are_a_closed_set_that_holds_no_live_catalogue():
    assert _shared.SCRATCH_META_SCHEMAS == {"ducklake_smoke", "ducklake_restore_drill", "ducklake_canary_rehearsal"}
    assert _shared.rt.SMOKE_META_SCHEMA in _shared.SCRATCH_META_SCHEMAS
    for live in (_shared.rt.META_SCHEMA, _shared.rt.TELEMETRY_PROD_META_SCHEMA):
        assert live not in _shared.SCRATCH_META_SCHEMAS
        assert live.lower() not in {name.lower() for name in _shared.SCRATCH_META_SCHEMAS}


def test_the_canary_script_names_a_scratch_catalogue():
    from scripts.ducklake_smoke import canary  # noqa: PLC0415

    assert canary._CANARY_SCRATCH_META == _shared.CANARY_META_SCHEMA


@pytest.mark.parametrize("scratch", ["ducklake_smoke", "ducklake_restore_drill", "ducklake_canary_rehearsal"])
def test_a_scratch_catalogue_name_is_returned_unchanged(scratch):
    assert _shared._require_scratch_catalog(scratch) == scratch


@pytest.mark.parametrize(
    "other",
    [
        "ducklake_ops",
        "DUCKLAKE_OPS",
        "DuckLake_Ops",
        "ducklake_telemetry",
        "Ducklake_Telemetry",
        "public",
        "ducklake_added_later",
        "DUCKLAKE_SMOKE",
        "ducklake_smoke\n",
        " ducklake_smoke",
        '"ducklake_smoke"',
        "ducklake_smoke;",
        "",
        None,
        42,
        ["ducklake_smoke"],
        {"ducklake_smoke": 1},
    ],
)
def test_any_name_outside_the_scratch_set_is_refused(other):
    with pytest.raises(DuckLakeRuntimeError, match="is not a scratch catalogue"):
        _shared._require_scratch_catalog(other)


_OWNER_DSN = {"username": "u", "password": "p", "host": "ep-main.eu.example.test", "dbname": "db", "sslmode": "require"}


def test_a_branch_dsn_keeps_the_owner_login_and_requires_channel_binding():
    owner = dict(_OWNER_DSN)
    assert _shared._branch_dsn(owner, "br-one.eu.example.test") == {
        **_OWNER_DSN,
        "host": "br-one.eu.example.test",
        "channel_binding": "require",
    }
    assert owner == _OWNER_DSN


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        42,
        "br-one.eu.example.test:5432",
        "br-one.eu.example.test.",
        "BR-ONE.eu.example.test",
        "br-one.eu.Example.Test",
        "evilexample.test",
        "br-one.evilexample.test",
        "example.test",
        "br-one.eu.example.test.other.test",
        "10.0.0.1",
        "br-one.eu.example.test/db",
        "br-one.eu.example.test dbname=x",
        "br-one.eu.example.test\n",
        "user@br-one.eu.example.test",
    ],
)
def test_a_branch_host_outside_the_owner_domain_or_not_a_plain_host_is_refused(bad):
    with pytest.raises(CatalogDrError, match="not a host of this project's database provider"):
        _shared._branch_dsn(dict(_OWNER_DSN), bad)


@pytest.mark.parametrize("owner_host", ["10.0.0.5", "localhost", "EP-MAIN.EU.EXAMPLE.TEST", "ep-main.eu.example.test."])
def test_an_owner_host_that_names_no_lower_case_domain_refuses_every_branch_host(owner_host):
    owner = {**_OWNER_DSN, "host": owner_host}
    for branch in ("10.1.0.5", "br-one.localhost", "br-one.eu.example.test", owner_host):
        with pytest.raises(CatalogDrError, match="not a host of this project's database provider"):
            _shared._branch_dsn(owner, branch)


def test_the_contract_states_the_scratch_catalogue_rule_and_the_branch_host_rule():
    contract = Path(__file__).resolve().parents[3] / "docs/contracts/ducklake_maintenance.yaml"
    verbs = yaml.safe_load(contract.read_text(encoding="utf-8"))["verbs"]
    for name in sorted(_shared.SCRATCH_META_SCHEMAS):
        assert name in verbs["catalog_reinit"]["payload_schema_ref"]
    assert "only a scratch catalogue" in verbs["restore_drill"]["payload_schema_ref"]
    assert "channel_binding=require" in verbs["clone_catalog"]["payload_schema_ref"]
    assert "last two labels of the owner DSN's host" in verbs["clone_catalog"]["payload_schema_ref"]


def test_require_data_path_accepts_s3_uri():
    assert _shared._require_data_path("s3://bucket/prefix/") == "s3://bucket/prefix/"


@pytest.mark.parametrize("bad", ["http://bucket/prefix/", "bucket/prefix/", "", None, 42])
def test_require_data_path_rejects_non_s3_uri(bad):
    with pytest.raises(DuckLakeRuntimeError, match="invalid data_path"):
        _shared._require_data_path(bad)


def test_emit_maintenance_metric_forwards_to_rt_emit_metric():
    with patch.object(_shared.rt, "emit_metric") as mock_emit:
        _shared._emit_maintenance_metric("SomeMetric", 3.0, profile="agent_platform_admin")
    mock_emit.assert_called_once_with(
        "SomeMetric", 3.0, namespace=_shared.maint.MAINTENANCE_CLOUDWATCH_NAMESPACE, profile="agent_platform_admin"
    )


def test_emit_maintenance_metric_passes_dimensions_through():
    with patch.object(_shared.rt, "emit_metric") as mock_emit:
        _shared._emit_maintenance_metric("StatsIndexValid", 1.0, dimensions={"MetaSchema": "ducklake_ops"})
    assert mock_emit.call_args.kwargs["dimensions"] == {"MetaSchema": "ducklake_ops"}


def test_data_path_is_the_env_pinned_default():
    assert _shared.DATA_PATH is None or _shared.DATA_PATH.startswith("s3://")


def test_catalog_dimensions_keep_the_ops_series_undimensioned():
    assert _shared.catalog_dimensions("ducklake_ops") is None
    assert _shared.catalog_dimensions("bad-name;") is None
    assert _shared.catalog_dimensions(None) is None
    assert _shared.catalog_dimensions("ducklake_telemetry") == {"MetaSchema": "ducklake_telemetry"}


def test_catalog_metrics_is_the_closed_alarm_input_set():
    assert _shared.CATALOG_METRICS == frozenset(
        {
            "MaintenanceBreakerTrip",
            "GcReferencedMissing",
            "GcDeletedSnapshots",
            "GcDeferredFiles",
            "GcDrainCutoffDays",
            "MergeOpsPassFailed",
            "MergeOpsTablesCount",
            "MergeOpsFilesAfterTotal",
            "MergeOpsDurationMs",
            "CatalogFileColumnStatsRows",
            "MergeOpsBacklogCommits",
            "MergeOpsGateUnreadable",
            "MergeOpsGateTriggered",
            "MergeOpsFilesBeforeTotal",
        }
    )
