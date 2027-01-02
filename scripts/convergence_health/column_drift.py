"""Live-table column drift alarm (rec-8195): the live columns of both production catalogs against the declared schema.

Runs on the hourly convergence-health tick inside --ducklake-drift, and alone as --column-drift. Alarm-not-gate: one
deduplicated rec per episode through scripts.rec_episode.run_episode, closed when the drift clears. The episode moves only
when both catalogs were read: a failed read raises, and a reader that does not serve the action yet is printed and skipped
(ducklake_code_drift alarms on deployed code that stays behind main).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Optional

from ontheloop.paths import role_rel
from scripts.rec_episode import run_episode
from src.common.ducklake_column_drift import OPS, TELEMETRY, ColumnDrift, compare_catalog
from src.common.ducklake_live_columns import ACTION, fetch_live_columns

SOURCE = "live_column_drift"
_MAX_LISTED = 40


class NotServedError(RuntimeError):
    """A reader answered 400 with an action list that lacks live_columns: its deployed code predates this check."""


def _default_readers(profile: Optional[str]) -> dict[str, Any]:
    from scripts.telemetry_capture.read_route import TelemetryReader  # noqa: PLC0415
    from src.common.ducklake_reader_client import make_reader  # noqa: PLC0415

    return {OPS: make_reader(profile=profile), TELEMETRY: TelemetryReader(profile=profile)}


def _live_tables(catalog: str, reader: Any) -> dict[str, Any]:
    from src.common.ducklake_reader_client import ReaderInvokeError  # noqa: PLC0415

    try:
        return fetch_live_columns(reader)
    except ReaderInvokeError as exc:
        served = (exc.body or {}).get("actions")
        if exc.status == 400 and isinstance(served, list) and ACTION not in served:
            raise NotServedError(f"the {catalog} reader does not serve {ACTION} yet") from exc
        raise


def _pending() -> Mapping[str, Mapping[str, list[str]]]:
    from ontheloop.paths import current  # noqa: PLC0415
    from scripts.checks.ops_governance.validate_reconcile_pending_gate import (  # noqa: PLC0415
        _load_sidecar,
        _pending_reconcile_map,
    )

    return _pending_reconcile_map(_load_sidecar(current().project_root))


def measure(
    readers: Optional[Mapping[str, Any]] = None,
    *,
    semantics: Optional[dict[str, Any]] = None,
    pending: Optional[Mapping[str, Mapping[str, list[str]]]] = None,
    profile: Optional[str] = None,
) -> ColumnDrift:
    """Both catalogs' drift: the derivation the sensor and --assert-columns-match share. Raises unless every read answered."""
    from src.common.ducklake_scd2_schema import load_field_semantics  # noqa: PLC0415

    readers = readers if readers is not None else _default_readers(profile)
    semantics = semantics if semantics is not None else load_field_semantics()
    pending = pending if pending is not None else _pending()
    drifts = [compare_catalog(name, _live_tables(name, reader), semantics, pending) for name, reader in readers.items()]
    return ColumnDrift(
        tuple(line for drift in drifts for line in drift.findings), tuple(line for drift in drifts for line in drift.notes)
    )


def _build_context(findings: tuple[str, ...]) -> str:
    listed = "; ".join(findings[:_MAX_LISTED])
    more = f"; and {len(findings) - _MAX_LISTED} more" if len(findings) > _MAX_LISTED else ""
    return (
        f"{len(findings)} difference(s) between the live DuckLake tables and the declared schema "
        f"({role_rel('field_semantics')}, generated from the table contracts): {listed}{more}. Either the contract "
        "or the live table is wrong: correct the contract by PR, or repair the live table through the admin maintenance "
        "verbs (reconcile_columns, provision_telemetry_catalog). This rec closes on the next hourly tick that reads both "
        "catalogs and finds no difference."
    )


def _build_fields(findings: tuple[str, ...]) -> dict[str, Any]:
    from scripts.ops_portal.acceptance_lint import registered_probe  # noqa: PLC0415

    return {
        "title": "Live DuckLake table columns differ from the declared schema",
        "file": role_rel("field_semantics"),
        "status": "open",
        "source": "live_column_drift",
        "priority": "High",
        "effort": "S",
        "risk": "high",
        "verification_tier": "V3",
        "context": _build_context(findings),
        "acceptance": registered_probe("live_column_drift", "--assert-columns-match"),
    }


def detect_column_drift(
    readers: Optional[Mapping[str, Any]] = None,
    *,
    semantics: Optional[dict[str, Any]] = None,
    pending: Optional[Mapping[str, Mapping[str, list[str]]]] = None,
    portal_caller: Optional[Callable[[str, dict[str, Any]], Any]] = None,
    open_recs: Optional[list[dict[str, Any]]] = None,
    profile: Optional[str] = None,
) -> dict[str, Any]:
    """File, update or close the one rec. Returns run_episode's result, or {"action": "not_served"}."""
    try:
        drift = measure(readers, semantics=semantics, pending=pending, profile=profile)
    except NotServedError as exc:
        print(f"[convergence_health] column_drift NOT SERVED: {exc}; nothing compared, no rec touched")
        return {"action": "not_served", "rec_id": None}
    found, noted = len(drift.findings), len(drift.notes)
    print(f"[convergence_health] column_drift compared both catalogs: {found} finding(s), {noted} note(s)")
    for line in drift.findings:
        print(f"[convergence_health] column_drift FINDING {line}")
    for line in drift.notes:
        print(f"[convergence_health] column_drift note {line}")
    context = _build_context(drift.findings)
    return run_episode(
        source=SOURCE,
        over_threshold=bool(drift.findings),
        build_fields=lambda: _build_fields(drift.findings),
        build_update=lambda existing: None if existing.get("context") == context else {"context": context},
        build_close=lambda existing: {
            "status": "closed",
            "resolution": "Both catalogs were read and every declared table's live columns match the declared schema.",
        },
        portal_caller=portal_caller,
        rows=open_recs,
        profile=profile,
    )
