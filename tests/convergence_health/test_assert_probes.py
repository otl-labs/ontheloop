"""The read-only --assert-converged and --assert-no-drift acceptance probes (rec-6345): exit 0 when the sensor's own
close leg would close, 1 while it would keep the rec open, 2 when a read fails; nothing is ever written."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from scripts.ci.convergence_classify import escalate_stale_pending_codification
from scripts.convergence_health import assert_probes as probes
from scripts.convergence_health.assess import RED_AGE_THRESHOLD_HOURS, STALE_GREEN_BACKLOG_THRESHOLD_HOURS, HealthVerdict
from scripts.convergence_health.escalate import escalate, over_threshold

SHA = "a" * 40
MAIN = "scripts.convergence_health.assert_probes"


def _verdict(**kw: Any) -> HealthVerdict:
    base: dict[str, Any] = {"status": "green", "red_age_hours": 0.0, "unapplied_backlog": 0, "severity": "none"}
    return HealthVerdict(**{**base, **kw})


TRIGGERS = {
    "stuck_approval": _verdict(stuck_approvals=[{"run": 1}]),
    "red_age": _verdict(status="red", red_age_hours=RED_AGE_THRESHOLD_HOURS + 1),
    "red_backlog": _verdict(status="red", unapplied_backlog=2),
    "stale_green_backlog": _verdict(unapplied_backlog=1, record_age_hours=STALE_GREEN_BACKLOG_THRESHOLD_HOURS + 1),
    "pending_codification": _verdict(pending_codification={"first_seen": "2026-12-01"}),
}


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def _converged(verdict: HealthVerdict | None, record: Any = None, **kw: Any) -> int:
    record = {"status": "green"} if record is None else record
    with (
        patch(f"{MAIN}.read_convergence_record", return_value=record),
        patch(f"{MAIN}.find_stuck_gated_approvals", return_value=[]),
        patch(f"{MAIN}.assess_health", return_value=verdict),
    ):
        return probes.main_assert_converged(s3_client=object(), **kw)


class TestAssertConverged:
    def test_exit_follows_the_shared_predicate(self, token: None) -> None:
        for name, verdict in TRIGGERS.items():
            assert _converged(verdict) == 1, name
        assert _converged(_verdict()) == 0

    def test_unmeasurable_without_record_or_token(self, token: None, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
        with patch(f"{MAIN}.read_convergence_record", return_value=None):
            assert probes.main_assert_converged(s3_client=object()) == 2
        monkeypatch.delenv("GH_TOKEN")
        with patch(f"{MAIN}.read_convergence_record", return_value={"status": "green"}):
            assert probes.main_assert_converged(s3_client=object()) == 2
        assert "UNMEASURABLE" in capsys.readouterr().out

    def test_unmeasurable_when_the_record_read_raises(self, token: None) -> None:
        with patch(f"{MAIN}.read_convergence_record", side_effect=RuntimeError("s3 down")):
            assert probes.main_assert_converged(s3_client=object()) == 2
        with patch("boto3.Session", side_effect=RuntimeError("no client")):
            assert probes.main_assert_converged(s3_client=object()) == 2

    def test_unmeasurable_on_rejected_token_or_api_error(self, token: None, capsys) -> None:
        for error in (HTTPError("u", 401, "Unauthorized", None, None), TimeoutError("slow")):  # type: ignore[arg-type]

            def caller(url: str, error: Exception = error) -> Any:
                raise error

            with patch(f"{MAIN}.read_convergence_record", return_value={"status": "green"}):
                assert probes.main_assert_converged(s3_client=object(), gh_caller=caller) == 2
        assert "UNMEASURABLE" in capsys.readouterr().out

    def test_unmeasurable_on_git_failure(self, token: None) -> None:
        failed = subprocess.CompletedProcess([], 128, stdout="", stderr="fatal")
        record = {"status": "green", "commit_sha": SHA}
        with (
            patch(f"{MAIN}.read_convergence_record", return_value=record),
            patch(f"{MAIN}.find_stuck_gated_approvals", return_value=[]),
            patch(f"{MAIN}.subprocess.run", return_value=failed),
        ):
            assert probes.main_assert_converged(s3_client=object()) == 2

    def test_a_waiting_apply_converges_and_a_failed_lookup_is_unmeasurable(self, token: None) -> None:
        record = {"status": "green", "commit_sha": SHA, "timestamp": "2026-06-27T00:00:00Z"}
        run = {"event": "push", "head_branch": "main", "status": "waiting", "html_url": "https://example.test/1"}

        def _exit(caller: Any) -> int:
            with (
                patch(f"{MAIN}.read_convergence_record", return_value=record),
                patch(f"{MAIN}.find_stuck_gated_approvals", return_value=[]),
            ):
                return probes.main_assert_converged(s3_client=object(), gh_caller=caller, git_runner=lambda cmd: "c1 msg")

        assert _exit(lambda url: {"workflow_runs": [run]}) == 0
        assert _exit(lambda url: {"workflow_runs": []}) == 1
        assert _exit(lambda url: 1 / 0) == 2

    def test_never_escalates(self, token: None) -> None:
        with (
            patch("scripts.convergence_health.escalate.escalate") as esc,
            patch("scripts.convergence_health.escalate.run_episode") as episode,
        ):
            _converged(TRIGGERS["red_age"])
            _converged(_verdict())
        esc.assert_not_called()
        episode.assert_not_called()


def _drift(stale: list[str], **kw: Any) -> int:
    result = (stale, SHA, "")
    with (
        patch(f"{MAIN}.ducklake_stale_functions", return_value=result),
        patch(f"{MAIN}.prod_stale_functions", return_value=result),
    ):
        return probes.main_assert_no_drift(**kw)


class TestAssertNoDrift:
    def test_exit_follows_the_stale_list(self) -> None:
        for channel in ("ducklake", "prod"):
            assert _drift([], channel=channel) == 0
            assert _drift(["fn-a"], channel=channel) == 1

    def test_unknown_or_missing_channel_is_unmeasurable(self) -> None:
        assert _drift([], channel=None) == 2
        assert _drift([], channel="sandbox") == 2

    def test_unmeasurable_on_error_or_git_failure(self) -> None:
        with patch(f"{MAIN}.ducklake_stale_functions", side_effect=RuntimeError("shallow clone")):
            assert probes.main_assert_no_drift("ducklake") == 2

        def derive(runner: Any, *_a: Any) -> tuple[list[str], str, str]:
            runner(["git", "log"])
            return [], SHA, ""

        failed = subprocess.CompletedProcess([], 128, stdout="", stderr="fatal")
        with patch(f"{MAIN}.prod_stale_functions", side_effect=derive), patch(f"{MAIN}.subprocess.run", return_value=failed):
            assert probes.main_assert_no_drift("prod") == 2

    def test_never_files(self) -> None:
        with (
            patch("scripts.convergence_health.code_drift.run_episode") as episode,
            patch("scripts.convergence_health.escalate.escalate") as esc,
        ):
            _drift(["fn-a"], channel="ducklake")
            _drift([], channel="prod")
        episode.assert_not_called()
        esc.assert_not_called()


def test_over_threshold_matches_escalate() -> None:
    for name, verdict in {**TRIGGERS, "clear": _verdict()}.items():
        calls: list[Any] = []
        with patch("scripts.convergence_health.escalate.run_episode", side_effect=lambda **kw: calls.append(kw) or {}):
            escalate(verdict, open_recs=[])
        assert calls[0]["over_threshold"] is over_threshold(verdict) is (name != "clear"), name


@pytest.mark.parametrize("channel", ["ducklake", "prod"])
def test_sensor_and_probe_share_the_stale_derivation(channel: str) -> None:
    from scripts.convergence_health import code_drift

    stale = (["fn-a"], SHA, "")
    with patch.object(code_drift, f"{channel}_stale_functions", return_value=stale) as shared:
        with patch.object(code_drift, "run_episode", return_value={"action": "none", "rec_id": None}) as episode:
            getattr(code_drift, f"detect_{channel}_code_drift")(
                git_runner=lambda argv: "", s3_client=SimpleNamespace(), open_recs=[]
            )
    shared.assert_called_once()
    assert episode.call_args.kwargs["over_threshold"] is True


def _record_probe(state: str | None, record: Any) -> int:
    with patch(f"{MAIN}.read_convergence_record", return_value=record):
        return probes.main_assert_record(state, s3_client=object())


class TestAssertRecord:
    def test_exit_follows_the_stored_record(self) -> None:
        gated = {"status": "green", "pending_gated": {"sha": SHA}}
        codification = {"status": "green", "pending_codification": {"sha": SHA}}
        for state, record, code in (
            ("green", {"status": "green"}, 0),
            ("green", gated, 0),
            ("no-pending-gated", codification, 0),
            ("no-pending-codification", gated, 0),
            ("no-pending-gated", gated, 1),
            ("no-pending-codification", codification, 1),
        ):
            assert _record_probe(state, record) == code, (state, record)

    @pytest.mark.parametrize("state", ["green", "no-pending-gated", "no-pending-codification"])
    def test_an_escalated_red_record_never_holds(self, state: str) -> None:
        stale = {"status": "green", "pending_codification": {"first_seen": "2026-01-01T00:00:00Z", "run_url": "u"}}
        red = escalate_stale_pending_codification(stale, datetime(2026, 1, 2, tzinfo=timezone.utc), "https://x/runs/1")
        assert red["status"] == "red" and "pending_codification" not in red
        assert _record_probe(state, red) == 1

    def test_unmeasurable_is_two(self, capsys: pytest.CaptureFixture[str]) -> None:
        for state, record in ((None, {"status": "green"}), ("other", {"status": "green"}), ("green", None), ("green", {})):
            assert _record_probe(state, record) == 2, (state, record)
        with patch(f"{MAIN}.read_convergence_record", side_effect=RuntimeError("denied")):
            assert probes.main_assert_record("green", s3_client=object()) == 2
        assert capsys.readouterr().out.count("UNMEASURABLE") == 5


@pytest.mark.parametrize(
    ("findings", "code", "line"),
    [
        ((), 0, "assert_columns_match OK"),
        (("ops.t: column a is declared, not live",), 1, "ops.t: column a is declared, not live"),
    ],
)
def test_assert_columns_match_exit_follows_the_findings(
    findings: tuple[str, ...], code: int, line: str, capsys: pytest.CaptureFixture[str]
) -> None:
    from src.common.ducklake_column_drift import ColumnDrift

    with patch.object(probes, "measure", return_value=ColumnDrift(findings, ())):
        assert probes.main_assert_columns_match() == code
    assert line in capsys.readouterr().out


def test_assert_columns_match_is_unmeasurable_when_a_read_fails(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(probes, "measure", side_effect=RuntimeError("refused")):
        assert probes.main_assert_columns_match() == 2
    assert "UNMEASURABLE: RuntimeError: refused" in capsys.readouterr().out
