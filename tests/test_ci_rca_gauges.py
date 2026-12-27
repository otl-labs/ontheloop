"""Unit tests for the dedup-effectiveness SLI in scripts.preflight.ci_rca_gauges (WS5).

All tests are free of live AWS, network, and DuckLake-reader dependencies: cache_rows /
open_recs are always injected, and the portal caller is injected for escalate tests.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from scripts.ops_portal.acceptance_lint import lint_acceptance_command
from scripts.ops_portal.closure_basis import MONITOR_CLEARED, basis_refusal
from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, AwaitingProofRefused
from scripts.ops_portal.registered_probes import registered_probe
from scripts.preflight.ci_rca_gauges import (
    DEDUP_EFFECTIVENESS_MIN_SAMPLE,
    DEDUP_EFFECTIVENESS_THRESHOLD,
    _build_dedup_effectiveness_fields,
    _compute_dedup_effectiveness,
    _escalate_ci_rca_probe_health,
    _escalate_dedup_effectiveness,
    assert_dedup_clear_exit_code,
    escalate_dedup_effectiveness,
    find_open_dedup_effectiveness_rec,
    print_dedup_effectiveness_gauge,
)

NOW = datetime(2026, 7, 10, 12, 0, tzinfo=timezone.utc)


def _rec(
    rec_id: str,
    fingerprint: str | None,
    created_days_ago: float = 1,
    status: str = "open",
    source: str = "ci_rca",
    file: str = "scripts/foo.py",
) -> dict:
    ts = NOW - timedelta(days=created_days_ago)
    ctx = {"fingerprint": fingerprint} if fingerprint else {}
    return {
        "id": rec_id,
        "source": source,
        "status": status,
        "file": file,
        "created_timestamp": ts.isoformat(),
        "context_v2_json": json.dumps(ctx) if ctx else "",
    }


# ---------------------------------------------------------------------------
# _compute_dedup_effectiveness
# ---------------------------------------------------------------------------


class TestComputeDedupEffectiveness:
    def test_none_cache_returns_none(self) -> None:
        assert _compute_dedup_effectiveness(None, now=NOW) is None

    def test_zero_fingerprinted_is_full_effectiveness(self) -> None:
        gauge = _compute_dedup_effectiveness([], window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 0
        assert gauge["duplicate_count"] == 0
        assert gauge["effectiveness"] == 1.0

    def test_no_duplicates_is_full_effectiveness(self) -> None:
        rows = [_rec("rec-1", "fp-a"), _rec("rec-2", "fp-b"), _rec("rec-3", "fp-c")]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 3
        assert gauge["duplicate_fingerprints"] == 0
        assert gauge["duplicate_count"] == 0
        assert gauge["effectiveness"] == 1.0

    def test_duplicate_fingerprint_group_lowers_effectiveness(self) -> None:
        """3 open recs share fp-a (should have deduped to 1) -- 2 are duplicates."""
        rows = [
            _rec("rec-1", "fp-a", created_days_ago=3),
            _rec("rec-2", "fp-a", created_days_ago=2),
            _rec("rec-3", "fp-a", created_days_ago=1),
            _rec("rec-4", "fp-b", created_days_ago=1),
        ]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 4
        assert gauge["distinct_fingerprints"] == 2
        assert gauge["duplicate_fingerprints"] == 1
        assert gauge["duplicate_count"] == 2
        assert gauge["effectiveness"] == pytest.approx(0.5)

    def test_ignores_closed_recs(self) -> None:
        rows = [_rec("rec-1", "fp-a", status="closed"), _rec("rec-2", "fp-a", status="closed")]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 0

    def test_ignores_non_ci_rca_source(self) -> None:
        rows = [_rec("rec-1", "fp-a", source="manual"), _rec("rec-2", "fp-a", source="manual")]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 0

    def test_ignores_rows_without_fingerprint(self) -> None:
        rows = [_rec("rec-1", None)]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 0

    def test_ignores_rows_with_non_empty_context_but_no_fingerprint_key(self) -> None:
        rows = [
            {
                "id": "rec-1",
                "source": "ci_rca",
                "status": "open",
                "created_timestamp": NOW.isoformat(),
                "context_v2_json": json.dumps({"failure_category": "code_regression"}),
            }
        ]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 0

    def test_window_filtering_excludes_old_rows(self) -> None:
        rows = [_rec("rec-1", "fp-a", created_days_ago=1), _rec("rec-2", "fp-b", created_days_ago=30)]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 1

    def test_malformed_context_v2_json_skipped(self) -> None:
        rows = [
            {
                "id": "rec-1",
                "source": "ci_rca",
                "status": "open",
                "created_timestamp": NOW.isoformat(),
                "context_v2_json": "{not valid json",
            }
        ]
        gauge = _compute_dedup_effectiveness(rows, window_days=14, now=NOW)
        assert gauge["total_fingerprinted"] == 0


# ---------------------------------------------------------------------------
# find_open_dedup_effectiveness_rec
# ---------------------------------------------------------------------------

_OWN_ACCEPTANCE = registered_probe("ci_rca", "--assert-dedup-clear")
_FOREIGN_ACCEPTANCES = {
    "dedup-probe-synthetic": "N/A -- synthetic probe rec, closed automatically by dedup-probe.yml.",
    "real-ci-failure": "bin/venv-python -m pytest tests/ci_rca/test_dedup.py -q",
    "other-registered-probe": registered_probe("ci_rca", "--assert-workflow-green"),
    "no-acceptance": None,
}


def _monitor_rec(rec_id: str, acceptance: str | None = _OWN_ACCEPTANCE, status: str = "open") -> dict:
    return {**_rec(rec_id, "fp-a", status=status, file="scripts/ci_rca/dedup.py"), "acceptance": acceptance}


class TestFindOpenDedupEffectivenessRec:
    def test_finds_matching_open_rec(self) -> None:
        rows = [
            _monitor_rec("rec-1"),
            _rec("rec-2", "fp-b", file="scripts/other.py"),
        ]
        found = find_open_dedup_effectiveness_rec(rows)
        assert found["id"] == "rec-1"

    def test_ignores_closed_marker_rec(self) -> None:
        rows = [_monitor_rec("rec-1", status="closed")]
        assert find_open_dedup_effectiveness_rec(rows) is None

    def test_ignores_non_marker_file(self) -> None:
        rows = [_rec("rec-1", "fp-a", file="scripts/ci_rca_evidence.py")]
        assert find_open_dedup_effectiveness_rec(rows) is None

    def test_no_match_returns_none(self) -> None:
        assert find_open_dedup_effectiveness_rec([]) is None


# ---------------------------------------------------------------------------
# escalate_dedup_effectiveness
# ---------------------------------------------------------------------------


def _gauge(total: int, duplicates: int, window_days: int = 14) -> dict:
    effectiveness = 1.0 - (duplicates / total) if total else 1.0
    return {
        "window_days": window_days,
        "total_fingerprinted": total,
        "distinct_fingerprints": total - duplicates,
        "duplicate_fingerprints": 1 if duplicates else 0,
        "duplicate_count": duplicates,
        "effectiveness": effectiveness,
    }


class TestEscalateDedupEffectiveness:
    def test_files_when_degraded_and_no_open_rec(self) -> None:
        gauge = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        assert gauge["effectiveness"] < DEDUP_EFFECTIVENESS_THRESHOLD
        caller = MagicMock(return_value="rec-900")

        result = escalate_dedup_effectiveness(gauge, open_recs=[], portal_caller=caller)

        assert result == {"action": "file", "rec_id": "rec-900"}
        caller.assert_called_once()
        action, fields = caller.call_args[0]
        assert action == "file"
        assert fields["source"] == "ci_rca"
        assert fields["file"] == "scripts/ci_rca/dedup.py"
        assert fields["status"] == "open"

    def test_updates_when_degraded_and_open_rec_exists(self) -> None:
        gauge = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        existing = _monitor_rec("rec-900")
        caller = MagicMock()

        result = escalate_dedup_effectiveness(gauge, open_recs=[existing], portal_caller=caller)

        assert result == {"action": "update", "rec_id": "rec-900"}
        caller.assert_called_once()
        action, fields = caller.call_args[0]
        assert action == "update"
        assert fields["id"] == "rec-900"

    def test_closes_when_recovered_and_open_rec_exists(self) -> None:
        gauge = _gauge(total=10, duplicates=0)
        existing = _monitor_rec("rec-900")
        caller = MagicMock()

        result = escalate_dedup_effectiveness(gauge, open_recs=[existing], portal_caller=caller)

        assert result == {"action": "close", "rec_id": "rec-900"}
        action, fields = caller.call_args[0]
        assert fields["status"] == "closed"

    def test_none_when_not_degraded_and_no_open_rec(self) -> None:
        gauge = _gauge(total=10, duplicates=0)
        caller = MagicMock()

        result = escalate_dedup_effectiveness(gauge, open_recs=[], portal_caller=caller)

        assert result == {"action": "none", "rec_id": None}
        caller.assert_not_called()

    def test_min_sample_gate_suppresses_escalation_on_tiny_sample(self) -> None:
        """Below min_sample, even 100% duplicate rate does not escalate."""
        gauge = _gauge(total=1, duplicates=1)
        caller = MagicMock()

        result = escalate_dedup_effectiveness(gauge, open_recs=[], portal_caller=caller)

        assert result == {"action": "none", "rec_id": None}
        caller.assert_not_called()

    def test_idempotent_repeated_calls_do_not_double_file(self) -> None:
        gauge = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        caller = MagicMock(return_value="rec-900")

        first = escalate_dedup_effectiveness(gauge, open_recs=[], portal_caller=caller)
        existing = _monitor_rec("rec-900")
        second = escalate_dedup_effectiveness(gauge, open_recs=[existing], portal_caller=caller)

        assert first["action"] == "file"
        assert second["action"] == "update"
        assert second["rec_id"] == "rec-900"

    def test_no_portal_caller_uses_real_file_rec(self) -> None:
        gauge = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        with pytest.MonkeyPatch.context() as mp:
            import scripts.ops_data_portal as p

            mock_file_rec = MagicMock(return_value="rec-901")
            mp.setattr(p, "file_rec", mock_file_rec)
            result = escalate_dedup_effectiveness(gauge, open_recs=[])
        assert result == {"action": "file", "rec_id": "rec-901"}
        mock_file_rec.assert_called_once()

    def test_no_portal_caller_uses_real_update_rec_on_update(self) -> None:
        gauge = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        existing = _monitor_rec("rec-900")
        with pytest.MonkeyPatch.context() as mp:
            import scripts.ops_data_portal as p

            mock_update_rec = MagicMock(return_value=True)
            mp.setattr(p, "update_rec", mock_update_rec)
            result = escalate_dedup_effectiveness(gauge, open_recs=[existing])
        assert result == {"action": "update", "rec_id": "rec-900"}
        mock_update_rec.assert_called_once()

    def test_no_portal_caller_uses_real_update_rec_on_close(self) -> None:
        gauge = _gauge(total=10, duplicates=0)
        existing = _monitor_rec("rec-900")
        with pytest.MonkeyPatch.context() as mp:
            import scripts.ops_data_portal as p

            mock_update_rec = MagicMock(return_value=True)
            mp.setattr(p, "update_rec", mock_update_rec)
            result = escalate_dedup_effectiveness(gauge, open_recs=[existing])
        assert result == {"action": "close", "rec_id": "rec-900"}
        mock_update_rec.assert_called_once()
        assert mock_update_rec.call_args.kwargs["acceptance_verdict"] == {"rec_id": "rec-900", "basis": "monitor_cleared"}


# ---------------------------------------------------------------------------
# _escalate_dedup_effectiveness (preflight wiring)
# ---------------------------------------------------------------------------


class TestEscalateDedupEffectivenessWiring:
    def test_skips_when_creds_unavailable(self) -> None:
        assert _escalate_dedup_effectiveness("unavailable", [], {"total_fingerprinted": 0}) is None

    def test_skips_when_cache_rows_none(self) -> None:
        assert _escalate_dedup_effectiveness("ok", None, {"total_fingerprinted": 0}) is None

    def test_skips_when_gauge_none(self) -> None:
        assert _escalate_dedup_effectiveness("ok", [], None) is None

    def test_delegates_to_escalate_when_all_present(self) -> None:
        gauge = _gauge(total=10, duplicates=0)
        result = _escalate_dedup_effectiveness("ok", [], gauge)
        assert result == {"action": "none", "rec_id": None}

    @pytest.mark.parametrize("acceptance", _FOREIGN_ACCEPTANCES.values(), ids=_FOREIGN_ACCEPTANCES.keys())
    def test_foreign_ci_rca_row_is_not_closed(self, acceptance: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.ops_data_portal as p

        row = {
            **_monitor_rec("rec-900", acceptance),
            "title": "A CI failure on the dedup module",
            "context": "Filed by someone other than the gauge.",
            "priority": "High",
            "effort": "S",
            "risk": "low",
        }
        write = MagicMock()
        monkeypatch.setattr(p, "_fetch_rec_from_reader", lambda *a, **k: dict(row))
        monkeypatch.setattr(p, "_ducklake_write", write)

        assert _escalate_dedup_effectiveness("ok", [row], _gauge(total=10, duplicates=0)) == {"action": "none", "rec_id": None}
        write.assert_not_called()

    def test_degraded_gauge_files_its_own_rec_beside_a_foreign_row(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import scripts.ops_data_portal as p

        file_rec, update_rec = MagicMock(return_value="rec-901"), MagicMock()
        monkeypatch.setattr(p, "file_rec", file_rec)
        monkeypatch.setattr(p, "update_rec", update_rec)
        degraded = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        foreign = _monitor_rec("rec-900", _FOREIGN_ACCEPTANCES["dedup-probe-synthetic"])

        assert _escalate_dedup_effectiveness("ok", [foreign], degraded) == {"action": "file", "rec_id": "rec-901"}
        update_rec.assert_not_called()

        own = {**_monitor_rec("rec-901"), **file_rec.call_args.args[0]}
        assert find_open_dedup_effectiveness_rec([foreign, own]) == own
        assert basis_refusal(MONITOR_CLEARED, own, {}) is None


# ---------------------------------------------------------------------------
# VP step 5 / AC4: only a classified-transient reader outage (is_reader_unavailable, Decision
# 155) is swallowed to a [WARN]; every other exception propagates. Replaces the old
# test_exception_in_escalate_is_caught_and_logged, which fed a TypeError-inducing bad_gauge and
# asserted it WAS swallowed -- the exact inverse of this acceptance criterion.
# ---------------------------------------------------------------------------


class TestEscalationExceptionNarrowing:
    def test_dedup_escalation_transient_swallowed(self, capsys) -> None:
        gauge = _gauge(total=10, duplicates=0)
        transient = RuntimeError("ducklake_writer file_ops ops_recommendations failed (HTTP 503): backend unavailable")
        with pytest.MonkeyPatch.context() as mp:
            import scripts.preflight.ci_rca_gauges as m

            mp.setattr(m, "escalate_dedup_effectiveness", MagicMock(side_effect=transient))
            result = m._escalate_dedup_effectiveness("ok", [], gauge)
        assert result is None
        assert "escalate_dedup_effectiveness() failed" in capsys.readouterr().err

    def test_dedup_escalation_non_transient_reraises(self) -> None:
        gauge = _gauge(total=10, duplicates=0)
        with pytest.MonkeyPatch.context() as mp:
            import scripts.preflight.ci_rca_gauges as m

            mp.setattr(m, "escalate_dedup_effectiveness", MagicMock(side_effect=ValueError("acceptance is lint-invalid")))
            with pytest.raises(ValueError):
                m._escalate_dedup_effectiveness("ok", [], gauge)

    def test_probe_health_escalation_transient_swallowed(self, capsys) -> None:
        gauge = {"low_or_undetermined_count": 1, "total_count": 5, "rate": 0.2}
        transient = RuntimeError("ducklake_writer file_ops ops_recommendations failed (HTTP 502): backend unavailable")
        with pytest.MonkeyPatch.context() as mp:
            import scripts.ci_rca.probe_health as ph

            mp.setattr(ph, "escalate", MagicMock(side_effect=transient))
            result = _escalate_ci_rca_probe_health("ok", [], gauge)
        assert result is None
        assert "ci_rca_probe_health.escalate() failed" in capsys.readouterr().err

    def test_probe_health_escalation_non_transient_reraises(self) -> None:
        gauge = {"low_or_undetermined_count": 1, "total_count": 5, "rate": 0.2}
        with pytest.MonkeyPatch.context() as mp:
            import scripts.ci_rca.probe_health as ph

            mp.setattr(ph, "escalate", MagicMock(side_effect=ValueError("acceptance is lint-invalid")))
            with pytest.raises(ValueError):
                _escalate_ci_rca_probe_health("ok", [], gauge)


# ---------------------------------------------------------------------------
# print_dedup_effectiveness_gauge
# ---------------------------------------------------------------------------


class TestPrintDedupEffectivenessGauge:
    def test_none_gauge_prints_nothing(self, capsys) -> None:
        print_dedup_effectiveness_gauge(None)
        assert capsys.readouterr().out == ""

    def test_prints_effectiveness_percentage(self, capsys) -> None:
        gauge = _gauge(total=10, duplicates=1)
        print_dedup_effectiveness_gauge(gauge)
        out = capsys.readouterr().out
        assert "90%" in out
        assert "CI-RCA dedup effectiveness" in out


class TestAcceptanceLint:
    """VP step 1 / AC1: the dedup builder's acceptance must pass the REAL linter, no mocking."""

    def test_dedup_acceptance_lint_valid(self) -> None:
        gauge = _gauge(total=DEDUP_EFFECTIVENESS_MIN_SAMPLE, duplicates=2)
        fields = _build_dedup_effectiveness_fields(gauge)
        assert lint_acceptance_command(fields["acceptance"]) == (True, None)


class TestAssertDedupClearCli:
    """VP step 6 / AC5: --assert-dedup-clear inverts correctly, reading only injected rows."""

    def test_assert_dedup_clear_exit_codes(self) -> None:
        clear_rows = [_rec(f"rec-{i}", f"fp-{i}") for i in range(DEDUP_EFFECTIVENESS_MIN_SAMPLE)]
        over_rows = [_rec("rec-dup-1", "fp-a"), _rec("rec-dup-2", "fp-a"), _rec("rec-dup-3", "fp-a")]
        assert assert_dedup_clear_exit_code(clear_rows, now=NOW) == 0
        assert assert_dedup_clear_exit_code(over_rows, now=NOW) != 0


def test_awaiting_proof_close_is_held() -> None:
    result = escalate_dedup_effectiveness(
        _gauge(total=10, duplicates=0),
        open_recs=[_monitor_rec("rec-900")],
        portal_caller=MagicMock(side_effect=AwaitingProofRefused("no")),
    )
    assert result == {"action": "held", "rec_id": "rec-900"}


def test_a_held_close_is_named_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    line = "held: rec-900 awaits a post-merge proof\n"
    held = {"action": "held", "rec_id": "rec-900"}
    recovered, recs = _gauge(total=10, duplicates=0), [_monitor_rec("rec-900")]
    portal = MagicMock(side_effect=AwaitingProofRefused("no"))
    assert escalate_dedup_effectiveness(recovered, recs, portal_caller=portal) == held
    assert capsys.readouterr().err == line
    with patch("scripts.ops_data_portal.update_rec", side_effect=AwaitingProofRefused("no")):
        assert escalate_dedup_effectiveness(recovered, recs) == held
    assert capsys.readouterr().err == line
    portal = MagicMock(side_effect=AcceptanceVerdictRefused("no record"))
    with pytest.raises(AcceptanceVerdictRefused, match="no record"):
        escalate_dedup_effectiveness(recovered, recs, portal_caller=portal)
    assert "held:" not in capsys.readouterr().err
