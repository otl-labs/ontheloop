"""Scratch-catalogue concern for src/lambdas/ducklake_maintenance/handler.py: catalog_reinit, restore_drill and
_drop_meta_schema accept only a member of _shared.SCRATCH_META_SCHEMAS and refuse every other name before any connection.

The Postgres driver is a stand-in placed in sys.modules, so these nodes need no driver wheel and run in every tier.
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest

import src.lambdas.ducklake_maintenance.handler as h
from src.common.ducklake_runtime import DuckLakeRuntimeError
from src.lambdas.ducklake_maintenance import _shared
from tests.fixtures.ducklake_maintenance_handler import _FULL_DSN, _response_body

pytestmark = pytest.mark.unit

_REFUSED = [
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
    "ducklake_smoke; --",
    42,
    ["ducklake_smoke"],
]
_SCRATCH = sorted(_shared.SCRATCH_META_SCHEMAS)


@pytest.fixture
def driver():
    fake = MagicMock()
    with patch.dict(sys.modules, {"psycopg2": fake}):
        yield fake


@pytest.mark.parametrize("name", [*_REFUSED, "", None])
def test_drop_meta_schema_refuses_every_other_name_before_any_connection(name, driver):
    with (
        patch.object(h.rt, "fetch_dsn", return_value=_FULL_DSN) as dsn_mock,
        pytest.raises(DuckLakeRuntimeError, match="is not a scratch catalogue"),
    ):
        h._drop_meta_schema(name, recreate=True)
    dsn_mock.assert_not_called()
    driver.connect.assert_not_called()


@pytest.mark.parametrize("name", _SCRATCH)
def test_drop_meta_schema_drops_each_scratch_catalogue(name, driver):
    with patch.object(h.rt, "fetch_dsn", return_value=_FULL_DSN), patch.object(h.rt, "libpq_conninfo", return_value="c"):
        assert h._drop_meta_schema(name) is True
    cursor = driver.connect.return_value.cursor.return_value.__enter__.return_value
    assert [call.args[0] for call in cursor.execute.call_args_list] == [f"DROP SCHEMA IF EXISTS {name} CASCADE"]


def _invoke_with_every_connection_watched(event, driver):
    with (
        patch.object(h, "_drop_meta_schema", return_value=True) as drop_mock,
        patch.object(h.rt, "fetch_dsn", return_value=_FULL_DSN),
        patch.object(h.rt, "open_connection") as open_mock,
    ):
        response = h.handler(event)
    return response, (drop_mock, open_mock, driver.connect)


def _assert_refused(response, mocks):
    assert response["statusCode"] == 500
    body = _response_body(response)
    assert body["error_type"] == "runtime" and "is not a scratch catalogue" in body["error"]
    for mock in mocks:
        mock.assert_not_called()


@pytest.mark.parametrize("name", _REFUSED)
def test_catalog_reinit_refuses_every_other_name_before_any_connection(name, driver):
    _assert_refused(
        *_invoke_with_every_connection_watched(
            {"action": "catalog_reinit", "data_path": "s3://b/ducklake/", "meta_schema": name, "confirm": name}, driver
        )
    )


@pytest.mark.parametrize("name", [*_REFUSED, "", None])
def test_restore_drill_refuses_every_other_scratch_name_before_any_connection(name, driver):
    _assert_refused(*_invoke_with_every_connection_watched({"action": "restore_drill", "scratch_meta": name}, driver))


@pytest.mark.parametrize("name", _SCRATCH)
def test_catalog_reinit_accepts_each_scratch_catalogue(name, driver):
    with patch.object(h.index_actions, "ensure_index_for", return_value={}):
        response, (drop_mock, open_mock, _connect) = _invoke_with_every_connection_watched(
            {"action": "catalog_reinit", "data_path": "s3://b/scratch/", "meta_schema": name, "confirm": name}, driver
        )
    assert response["statusCode"] == 200
    drop_mock.assert_called_once_with(name, recreate=True)
    assert open_mock.call_args.kwargs["meta_schema"] == name


def test_restore_drill_defaults_to_its_own_scratch_catalogue(driver):
    with (
        patch.object(h, "_drop_meta_schema", side_effect=RuntimeError("reached the first drop")) as drop_mock,
        patch.object(h.rt, "fetch_dsn", return_value=_FULL_DSN),
        pytest.raises(RuntimeError, match="reached the first drop"),
    ):
        h.action_restore_drill({"action": "restore_drill"}, None)
    drop_mock.assert_called_once_with(_shared.RESTORE_DRILL_META_SCHEMA, recreate=True)
