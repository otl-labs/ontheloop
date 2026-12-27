"""main()-branch coverage for a handful of edge paths that predate this plan and were never
exercised through the officially-mapped tests/session/preflight/ package (only through the
separate tests/test_session_preflight_decomposition.py equivalence suite, which
scripts.test_coverage_checker's map_source_to_test does not include in preflight.py's coverage
run): the wrong-venv CRITICAL branch, the log-sync-committed uncommitted-flag clear, the
terraform_pending tuple-unpack branch, the warm_sync
exception path, and the PYTEST_CURRENT_TEST-absent S3_LOG_BUCKET default. New in
PLAN-convergence-health-prod-drift-red -- touching scripts/session/preflight.py for the
convergence-sensor-liveness wiring pushed the file's coverage measurement into failing territory,
surfacing this pre-existing gap (Decision 128/102 decompose-by-default: a new file rather than
growing the already near-budget test_main_report.py).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

boto3 = pytest.importorskip("boto3")

from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, AwaitingProofRefused  # noqa: E402
from scripts.preflight import summary  # noqa: E402
from tests.fixtures.session_preflight_module import preflight as _preflight  # noqa: E402


class TestPytestCurrentTestAbsent:
    def test_s3_log_bucket_defaulted_when_pytest_current_test_absent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When PYTEST_CURRENT_TEST is absent (a real, non-test invocation), main() defaults
        S3_LOG_BUCKET so downstream log-storage calls have a bucket to target.

        main()'s own os.environ.setdefault(...) call is an UNTRACKED mutation from
        monkeypatch's perspective (monkeypatch.delenv on an already-absent key registers no
        undo action, since it never touched anything) -- a bare monkeypatch.delenv setup with
        no explicit teardown here would leak S3_LOG_BUCKET into every later test in this
        process (scripts.s3_log_store.get_backend() then reports "s3" instead of "local"
        repo-wide). The try/finally below is the deliberate, explicit cleanup.
        """
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
        try:
            with (
                patch("scripts.preflight.env_git.check_venv", return_value=True),
                patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
                patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
                patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
                patch(
                    "scripts.preflight.session_history.read_session_history",
                    return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
                ),
                patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
                patch("scripts.preflight.context_docs.read_context_files", return_value={}),
                patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
                patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
                # The stub overrides the package autouse fixture's live_state_dict memo, so this
                # test skips even the one-per-process live compute for behaviour it does not
                # exercise.
                patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
                patch("builtins.print"),
            ):
                _preflight.main()
            assert os.environ.get("S3_LOG_BUCKET") == "agent-platform-data-lake"
        finally:
            os.environ.pop("S3_LOG_BUCKET", None)


class TestWrongVenvCriticalBranch:
    def test_wrong_venv_prints_critical_and_activate_hint(self, tmp_path: Path) -> None:
        printed: list[str] = []

        def _capture(*args: object, **kwargs: object) -> None:
            printed.append(" ".join(str(a) for a in args))

        with (
            patch("scripts.preflight.env_git.check_venv", return_value=False),
            patch("scripts.preflight.env_git._print_activate_hint") as mock_hint,
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
            patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            # The stub overrides the package autouse fixture's live_state_dict memo, so this
            # test skips even the one-per-process live compute for behaviour it does not
            # exercise.
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
            patch("builtins.print", side_effect=_capture),
        ):
            exit_code = _preflight.main()
        assert exit_code == 1
        mock_hint.assert_called_once()
        assert any("CRITICAL: Wrong virtual environment" in line for line in printed)


class TestLogSyncCommittedClearsUncommitted:
    def test_committed_log_sync_clears_uncommitted_flag(self, tmp_path: Path) -> None:
        preflight_report = _preflight.report_path()
        with (
            patch("scripts.preflight.env_git.check_venv", return_value=True),
            patch(
                "scripts.preflight.env_git.run_log_sync",
                return_value={"status": "committed", "files": ["logs/.session-log.md"]},
            ),
            # get_git_status reports dirty (True); the committed log-sync result must override it.
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", True, [])),
            patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            # The stub overrides the package autouse fixture's live_state_dict memo, so this
            # test skips even the one-per-process live compute for behaviour it does not
            # exercise.
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
            patch("builtins.print"),
        ):
            _preflight.main()
        report = json.loads(preflight_report.read_text(encoding="utf-8"))
        assert report["uncommitted_changes"] is False


class TestTerraformPendingTupleUnpack:
    def test_tuple_result_unpacks_terraform_pending_and_convergence_health(self, tmp_path: Path) -> None:
        """check_terraform_pending's documented return shape is (bool|None, dict|None) -- a real
        tuple, not the bare bool most other tests in this package stub it to."""
        preflight_report = _preflight.report_path()
        convergence_health = {"status": "green", "red_age_hours": 0.0, "unapplied_backlog": 0, "stuck_approvals": 0}
        with (
            patch("scripts.preflight.env_git.check_venv", return_value=True),
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
            patch(
                "scripts.preflight.aws_infra.check_terraform_pending",
                return_value=(True, convergence_health),
            ),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            # The stub overrides the package autouse fixture's live_state_dict memo, so this
            # test skips even the one-per-process live compute for behaviour it does not
            # exercise.
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
            patch("builtins.print"),
        ):
            _preflight.main()
        report = json.loads(preflight_report.read_text(encoding="utf-8"))
        assert report["terraform_pending"] is True
        assert report["convergence_health"] == convergence_health


class TestWarmSyncExceptionWhenCredsOk:
    def test_warm_sync_exception_does_not_crash_main(self, tmp_path: Path) -> None:
        """creds_status == 'ok' takes the warm_sync branch; a raised exception there is
        best-effort and must not propagate out of main()."""
        preflight_report = _preflight.report_path()
        with (
            patch("scripts.preflight.env_git.check_venv", return_value=True),
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
            patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="ok"),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            patch("scripts.sync.ops.warm_sync", side_effect=RuntimeError("neon unreachable")),
            # The stub overrides the package autouse fixture's live_state_dict memo, so this
            # test skips even the one-per-process live compute for behaviour it does not
            # exercise.
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
            patch("builtins.print"),
        ):
            exit_code = _preflight.main()
        assert exit_code == 0
        report = json.loads(preflight_report.read_text(encoding="utf-8"))
        assert report["creds_status"] == "ok"
        # warm_sync's exception is swallowed -- recommendation_sync stays at its pre-warm-up default.
        assert report["recommendation_sync"] == {}


class TestProvisionalContractsEmpty:
    def test_no_provisional_contracts_due_prints_none(self, tmp_path: Path) -> None:
        printed: list[str] = []

        def _capture(*args: object, **kwargs: object) -> None:
            printed.append(" ".join(str(a) for a in args))

        with (
            patch("scripts.preflight.env_git.check_venv", return_value=True),
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
            patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            patch("scripts.preflight.context_docs._scan_provisional_contracts", return_value=[]),
            # The stub overrides the package autouse fixture's live_state_dict memo, so this
            # test skips even the one-per-process live compute for behaviour it does not
            # exercise.
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
            patch("builtins.print", side_effect=_capture),
        ):
            _preflight.main()
        output = "\n".join(printed)
        assert "--- Provisional contracts due ---" in output
        assert "  (none)" in printed


class TestCiRcaLivenessRenderer:
    """rec-3638: main() renders the ci_rca_liveness_alert payload to stderr at session open."""

    def _run_main(self, tmp_path: Path, *, liveness_alert: dict | None) -> None:
        with (
            patch("scripts.preflight.env_git.check_venv", return_value=True),
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
            patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=liveness_alert),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
        ):
            _preflight.main()

    def test_alert_payload_is_rendered_to_stderr(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        alert = {"run_url": "https://github.com/benjamin-blake/theseus/actions/runs/1", "elapsed_minutes": 45.0}
        self._run_main(tmp_path, liveness_alert=alert)
        err = capsys.readouterr().err
        assert alert["run_url"] in err
        assert "45.0" in err

    def test_no_alert_prints_nothing(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        self._run_main(tmp_path, liveness_alert=None)
        err = capsys.readouterr().err
        assert "CI-RCA liveness alert" not in err


class TestRefusedClose:
    def _main(self, probe_health: dict[str, object], dedup: dict[str, object]) -> tuple[int, dict, dict[str, MagicMock]]:
        with (
            patch("scripts.preflight.env_git.check_venv", return_value=True),
            patch("scripts.preflight.env_git.get_git_status", return_value=("claude/test", False, [])),
            patch("scripts.preflight.aws_infra.check_terraform_pending", return_value=False),
            patch("scripts.preflight.aws_infra.check_credentials", return_value="unavailable"),
            patch(
                "scripts.preflight.session_history.read_session_history",
                return_value={"status": "empty", "window_days": 2, "recent_sessions": [], "last_session": ""},
            ),
            patch("scripts.preflight.recs_cache._count_recommendations_reader", return_value=(0, 0, 0, [])),
            patch("scripts.preflight.context_docs.read_context_files", return_value={}),
            patch("scripts.preflight.ci_rca_signals._check_ci_rca_liveness", return_value=None),
            patch("scripts.preflight.ci_rca_signals._check_convergence_sensor_liveness", return_value=None),
            patch("session_preflight.platform_roadmap.compute_state_dict", return_value={}),
            patch("scripts.preflight.ci_rca_gauges._escalate_ci_rca_probe_health", **probe_health) as first,
            patch("scripts.preflight.ci_rca_gauges._escalate_dedup_effectiveness", **dedup) as second,
        ):
            code = _preflight.main()
        report = json.loads(_preflight.report_path().read_text(encoding="utf-8"))
        return code, report, {"probe_health": first, "dedup": second}

    def test_a_refused_close_is_named_and_the_run_finishes_red(self, capsys: pytest.CaptureFixture[str]) -> None:
        refusal = {"side_effect": AcceptanceVerdictRefused("rec-77: acceptance is no registered probe")}
        closed = {"return_value": {"action": "close", "rec_id": "rec-78"}}
        for probe_health, dedup, key in (
            (refusal, closed, "ci_rca_probe_health_escalation"),
            (closed, refusal, "dedup_effectiveness_escalation"),
        ):
            code, report, called = self._main(probe_health, dedup)
            out, err = capsys.readouterr()
            assert code == 1
            assert report[key] == {"action": "refused", "reason": "rec-77: acceptance is no registered probe"}
            called["dedup"].assert_called_once()
            assert f"refused_closes={key}" in out and "REFUSED CLOSE rec-77" in err

    def test_both_refused_closes_are_named(self, capsys: pytest.CaptureFixture[str]) -> None:
        reasons = {
            "ci_rca_probe_health_escalation": "rec-77: acceptance is no registered probe",
            "dedup_effectiveness_escalation": "rec-78: acceptance is no registered probe",
        }
        code, report, _ = self._main(*({"side_effect": AcceptanceVerdictRefused(reason)} for reason in reasons.values()))
        out, err = capsys.readouterr()
        assert code == 1
        assert {key: report[key] for key in reasons} == {k: {"action": "refused", "reason": r} for k, r in reasons.items()}
        assert f"refused_closes={','.join(reasons)}" in out
        assert all(f"REFUSED CLOSE {reason}" in err for reason in reasons.values())

    def test_a_held_close_that_reaches_the_wrapper_is_not_a_refusal(self, capsys: pytest.CaptureFixture[str]) -> None:
        held = {"side_effect": AwaitingProofRefused("rec-77: PROOF-GATED")}
        code, report, called = self._main(held, {"return_value": None})
        out, err = capsys.readouterr()
        assert code == 0
        assert report["ci_rca_probe_health_escalation"] == {"action": "held", "reason": "rec-77: PROOF-GATED"}
        called["dedup"].assert_called_once()
        assert "refused_closes" not in out
        assert "held: rec-77: PROOF-GATED" in err and "REFUSED CLOSE" not in err

    def test_no_refusal_exits_zero_and_other_errors_still_raise(self, capsys: pytest.CaptureFixture[str]) -> None:
        for outcome in ({"action": "held", "rec_id": "rec-77"}, None):
            code, _, _ = self._main({"return_value": outcome}, {"return_value": None})
            assert code == 0
            assert "refused_closes" not in capsys.readouterr().out
        with pytest.raises(ValueError, match="bad field"):
            self._main({"side_effect": ValueError("bad field")}, {"return_value": None})

    def test_the_summary_without_a_refusal_is_the_text_it_always_was(self) -> None:
        report = {"venv_ok": True, "creds_status": "ok", "branch": "b", "open_recommendations": 3}
        report["ci_rca_unresolved_recs"] = []
        report["dedup_effectiveness_escalation"] = {"action": "held"}
        assert summary._format_preflight_summary(report, Path("r.json")) == (
            "Preflight OK -> r.json\n"
            "  venv=True creds=ok branch=b main=(? behind, ? ahead)\n"
            "  open_recs=3 non_automatable=None ci_rca=0 ci_rca_open_total=None\n"
            "  Read the report file for full constraint detail."
        )
