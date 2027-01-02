"""The live-column drift sensor: one rec per episode, closed only by a full clean read of both catalogs (rec-8195)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from scripts.convergence_health import assert_probes, column_drift
from scripts.convergence_health.__main__ import _dispatch
from scripts.convergence_health.column_drift import NotServedError, detect_column_drift, measure
from src.common.ducklake_column_drift import OPS, TELEMETRY
from src.common.ducklake_reader_client import ReaderInvokeError
from tests.fixtures.live_columns import LiveReader, matching, matching_readers

pytestmark = pytest.mark.unit


class Portal:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, action: str, fields: dict[str, Any]) -> str:
        self.calls.append((action, fields))
        return "rec-1"


def _drifted(column: str = "title") -> dict[str, LiveReader]:
    readers = matching_readers()
    del readers[OPS].answer["ops_recommendations_current"][column]
    return readers


def _tick(readers: dict[str, LiveReader], rows: list[dict[str, Any]], portal: Portal) -> str:
    return detect_column_drift(readers, pending={}, portal_caller=portal, open_recs=rows)["action"]


def _unknown_action() -> ReaderInvokeError:
    return ReaderInvokeError("live_columns", 400, "", {"ok": False, "error": "unknown action", "actions": ["describe"]})


def test_column_drift_episode_lifecycle(capsys: pytest.CaptureFixture[str]) -> None:
    portal = Portal()
    assert _tick(matching_readers(), [], portal) == "none"
    assert "column_drift compared both catalogs: 0 finding(s)" in capsys.readouterr().out
    assert _tick(_drifted(), [], portal) == "file"
    ((_, filed),) = portal.calls
    assert filed["source"] == "live_column_drift"
    assert "ops.ops_recommendations_current: column title is declared, not live" in filed["context"]
    assert filed["acceptance"] == "bin/venv-python -m scripts.convergence_health --assert-columns-match"

    row = {"id": "rec-1", **filed}
    assert _tick(_drifted(), [row], portal) == "unchanged"
    assert _tick(_drifted("context"), [row], portal) == "update"
    assert _tick(matching_readers(), [row], portal) == "close"
    assert [action for action, _ in portal.calls] == ["file", "update", "close"]
    assert portal.calls[-1][1]["status"] == "closed"


def test_pending_columns_are_printed_and_never_filed(capsys: pytest.CaptureFixture[str]) -> None:
    portal = Portal()
    pending = {"ops_recommendations": {"history": [], "current": ["title"]}}
    assert detect_column_drift(_drifted(), pending=pending, portal_caller=portal, open_recs=[])["action"] == "none"
    assert portal.calls == [] and "pending_reconcile" in capsys.readouterr().out


@pytest.mark.parametrize("unserved", [OPS, TELEMETRY])
def test_a_reader_that_does_not_serve_the_action_moves_no_rec(unserved: str, capsys: pytest.CaptureFixture[str]) -> None:
    portal, readers = Portal(), _drifted()
    readers[unserved] = LiveReader(_unknown_action())
    open_row = {"id": "rec-1", "source": "live_column_drift", "status": "open", "context": ""}
    for rows in ([], [open_row]):
        assert _tick(readers, rows, portal) == "not_served"
    assert portal.calls == [] and f"the {unserved} reader does not serve" in capsys.readouterr().out


@pytest.mark.parametrize(
    "error",
    [
        ReaderInvokeError("live_columns", 500, "", {"ok": False, "error_type": "runtime"}),
        ReaderInvokeError("live_columns", 400, "", {"ok": False, "actions": ["live_columns"]}),
        ReaderInvokeError("live_columns", 400, "", None),
        RuntimeError("unreachable"),
    ],
)
def test_any_other_failed_read_raises_and_moves_no_rec(error: Exception) -> None:
    portal, readers = Portal(), matching_readers()
    readers[TELEMETRY] = LiveReader(error)
    with pytest.raises(type(error)) as caught:
        _tick(readers, [{"id": "rec-1", "source": "live_column_drift", "status": "open", "context": ""}], portal)
    assert not isinstance(caught.value, NotServedError) and portal.calls == []


def test_pending_map_comes_from_the_sidecar() -> None:
    assert {"ops_recommendations", "telemetry_sessions"} <= set(column_drift._pending())


@pytest.mark.parametrize(("readers", "code"), [(matching_readers, 0), (_drifted, 1)])
def test_assert_probe_exit_follows_the_measure(readers: Any, code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(column_drift, "_default_readers", lambda profile: readers())
    assert assert_probes.main_assert_columns_match() == code


def test_assert_probe_is_unmeasurable_when_a_read_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    for error in (_unknown_action(), RuntimeError("down")):
        broken = {OPS: LiveReader(matching(OPS)), TELEMETRY: LiveReader(error)}
        monkeypatch.setattr(column_drift, "_default_readers", lambda profile, broken=broken: broken)
        assert assert_probes.main_assert_columns_match() == 2


def test_measure_joins_both_catalogs() -> None:
    readers = _drifted()
    del readers[TELEMETRY].answer["telemetry_sessions"]["event_id"]
    assert measure(readers, pending={}).findings == (
        "ops.ops_recommendations_current: column title is declared, not live",
        "telemetry.telemetry_sessions: column event_id is declared, not live",
    )


class TestCommandRoutes:
    @pytest.mark.parametrize(("code", "columns", "rc"), [(None, None, 0), ("boom", None, 1), (None, "boom", 1)])
    def test_ducklake_drift_runs_both_sensors_and_either_failure_is_red(self, code: Any, columns: Any, rc: int) -> None:
        result = {"action": "none", "rec_id": None}
        package = "scripts.convergence_health.__main__"
        with (
            patch(f"{package}.detect_ducklake_code_drift", side_effect=RuntimeError(code) if code else [result]) as first,
            patch(f"{package}.detect_column_drift", side_effect=RuntimeError(columns) if columns else [result]) as second,
        ):
            assert _dispatch(["--ducklake-drift"]) == rc
        first.assert_called_once()
        second.assert_called_once()

    def test_column_drift_runs_alone(self) -> None:
        package = "scripts.convergence_health.__main__"
        with (
            patch(f"{package}.detect_ducklake_code_drift") as first,
            patch(f"{package}.detect_column_drift", return_value={"action": "none"}),
        ):
            assert _dispatch(["--column-drift"]) == 0
        first.assert_not_called()

    def test_assert_columns_match_routes_to_the_probe(self) -> None:
        with patch("scripts.convergence_health.assert_probes.main_assert_columns_match", return_value=2) as probe:
            assert _dispatch(["--assert-columns-match"]) == 2
        probe.assert_called_once_with()


def test_the_default_readers_are_the_two_catalog_readers_of_the_given_profile() -> None:
    with (
        patch("src.common.ducklake_reader_client.make_reader") as ops,
        patch("scripts.telemetry_capture.read_route.TelemetryReader") as telemetry,
    ):
        readers = column_drift._default_readers("some-profile")
    assert readers == {OPS: ops.return_value, TELEMETRY: telemetry.return_value}
    ops.assert_called_once_with(profile="some-profile")
    telemetry.assert_called_once_with(profile="some-profile")
