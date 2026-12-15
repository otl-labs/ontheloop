"""Decision 301 cl.4 copy pin: the runtime's connection settings equal adapters.ducklake.connection_settings (rec-6153)."""

from __future__ import annotations

import types
from typing import Any

import pytest

from src.common import ducklake_runtime as rt
from src.common import ducklake_scd2_schema as schema
from src.common.ducklake_version import pinned_duckdb_version
from tests.fixtures.ducklake_fakes import FakeCon

pytestmark = pytest.mark.unit

_DSN = {
    "host": "ep-test.example.invalid",
    "dbname": "ducklake_ops",
    "username": "ducklake_ops",
    "password": "fixture-pw",  # pragma: allowlist secret -- fake fixture value
    "sslmode": "require",
    "meta_schema": "ducklake_ops",
}


def _render(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return f"'{value}'"


def _mismatches(block: dict[str, Any], sqls: list[str]) -> list[str]:
    return [f"SET {key}={_render(value)}" for key, value in block.items() if f"SET {key}={_render(value)}" not in sqls]


def _baked_sqls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    con = FakeCon()
    fake_duckdb = types.SimpleNamespace(connect=lambda: con, __version__=pinned_duckdb_version())
    monkeypatch.setattr(rt.ducklake_spike, "_require_duckdb", lambda: fake_duckdb)
    monkeypatch.setattr(rt.ducklake_spike, "_set_s3_credentials", lambda c, profile=None: None)
    rt.open_connection(dsn=_DSN, data_path="s3://x/y/", extension_directory="/opt/duckdb_extensions")
    return [s for s, _ in con.executed]


def test_runtime_settings_match_adapter_block(monkeypatch: pytest.MonkeyPatch) -> None:
    block = schema.ducklake_adapter(schema.load_field_semantics())["connection_settings"]
    assert block
    assert _mismatches(block, _baked_sqls(monkeypatch)) == []


def test_pin_reports_an_altered_block(monkeypatch: pytest.MonkeyPatch) -> None:
    block = dict(schema.ducklake_adapter(schema.load_field_semantics())["connection_settings"])
    block["ducklake_default_data_inlining_row_limit"] = 1
    assert _mismatches(block, _baked_sqls(monkeypatch)) == ["SET ducklake_default_data_inlining_row_limit=1"]
