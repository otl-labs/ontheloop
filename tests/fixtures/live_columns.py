"""A live-columns answer that matches the declared schema, built from field_semantics itself."""

from __future__ import annotations

import copy
from typing import Any

from src.common.ducklake_column_drift import OPS, TELEMETRY, _expected
from src.common.ducklake_maintenance_scope import build_registry
from src.common.ducklake_scd2_schema import load_field_semantics


def matching(catalog: str) -> dict[str, dict[str, dict[str, Any]]]:
    sem = load_field_semantics()
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for physical, row in build_registry(sem).items():
        spec = sem["ops_tables"].get(row.table_id)
        if spec is not None and _expected(catalog, row, spec):
            out[physical] = {
                name: {"type": col["sql_type"], "nullable": bool(col.get("nullable", True))}
                for name, col in spec["columns"].items()
            }
    return copy.deepcopy(out)


class LiveReader:
    """A reader whose live_columns action answers a fixed schema, or raises."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def _invoke(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert payload == {"action": "live_columns"}
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"ok": True, "tables": self.answer}


def matching_readers() -> dict[str, LiveReader]:
    return {OPS: LiveReader(matching(OPS)), TELEMETRY: LiveReader(matching(TELEMETRY))}
