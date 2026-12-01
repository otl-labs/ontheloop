"""Unit tests for scripts.convergence_health.record (rec-2709 Wave 6 package-mirror).

Convergence-record read + red/record-age helpers + unapplied-terraform-commit counting. Free
of live AWS/git dependencies: the S3 client and git runner are injected.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

# botocore is imported lazily inside two tests (from botocore.exceptions import ClientError).
# Import boto3 at MODULE scope so the fast tier's cheap `--collect-only` pass sees the heavy-dep
# requirement and defers this file PROACTIVELY to the full tier (boto3/botocore are excluded from
# requirements-fast.txt) instead of running it and hitting a runtime ModuleNotFoundError. See
# scripts/checks/_scaffolding.py::partition_changed_tests_by_collectability.
import boto3  # noqa: F401
import pytest

from scripts.convergence_health import (
    count_unapplied_tf_commits,
    derive_red_since,
    read_convergence_record,
    read_infra_error_marker,
    record_age_hours,
    red_age_hours,
)
from scripts.convergence_health.record import derive_red_cause, read_pending_codification_marker
from tests.fixtures import rewritten_repo as rw


class TestDeriveRedSince:
    def test_uses_drift_detected_at_when_present(self) -> None:
        rec = {
            "status": "red",
            "timestamp": "2026-06-24T22:09:58Z",
            "drift_detected_at": "2026-06-26T11:52:07Z",
        }
        rs = derive_red_since(rec)
        assert rs.isoformat().startswith("2026-06-26"), rs

    def test_falls_back_to_timestamp_when_no_drift_detected_at(self) -> None:
        rec = {"status": "red", "timestamp": "2026-06-24T22:09:58Z"}
        rs = derive_red_since(rec)
        assert rs.isoformat().startswith("2026-06-24"), rs

    def test_empty_record_returns_epoch(self) -> None:
        rs = derive_red_since({})
        assert rs == datetime(1970, 1, 1, tzinfo=timezone.utc)


class TestRedAgeHours:
    def test_red_age_boundary_exceeds_threshold(self) -> None:
        rec = {
            "status": "red",
            "timestamp": "2026-06-24T22:09:58Z",
            "drift_detected_at": "2026-06-26T11:52:07Z",
        }
        now = datetime(2026, 6, 27, 0, 0, tzinfo=timezone.utc)
        age = red_age_hours(rec, now=now)
        assert age > 6, f"expected age > 6h, got {age}"

    def test_returns_zero_for_green_record(self) -> None:
        rec = {"status": "green", "timestamp": "2026-06-27T00:00:00Z"}
        assert red_age_hours(rec) == 0.0

    def test_returns_zero_for_unknown_status(self) -> None:
        rec = {"status": "unknown", "timestamp": "2026-06-27T00:00:00Z"}
        assert red_age_hours(rec) == 0.0

    def test_under_threshold(self) -> None:
        rec = {
            "status": "red",
            "timestamp": "2026-06-27T00:00:00Z",
            "drift_detected_at": "2026-06-27T00:00:00Z",
        }
        now = datetime(2026, 6, 27, 3, 0, tzinfo=timezone.utc)
        age = red_age_hours(rec, now=now)
        assert age == pytest.approx(3.0, abs=0.01)

    def test_now_defaults_to_current_time_when_not_provided(self) -> None:
        """The now=None default path resolves datetime.now(timezone.utc) internally."""
        rec = {
            "status": "red",
            "timestamp": "2020-01-01T00:00:00Z",
            "drift_detected_at": "2020-01-01T00:00:00Z",
        }
        assert red_age_hours(rec) > 0


class TestRecordAgeHours:
    def test_computes_age_against_provided_now(self) -> None:
        rec = {"status": "green", "timestamp": "2026-06-27T00:00:00Z"}
        now = datetime(2026, 6, 27, 3, 0, tzinfo=timezone.utc)
        assert record_age_hours(rec, now=now) == pytest.approx(3.0, abs=0.01)

    def test_now_defaults_to_current_time_when_not_provided(self) -> None:
        """The now=None default path resolves datetime.now(timezone.utc) internally."""
        rec = {"status": "green", "timestamp": "2020-01-01T00:00:00Z"}
        assert record_age_hours(rec) > 0


class TestCountUnappliedTfCommits:
    def test_counts_commits_from_mocked_git_log(self) -> None:
        output = "abc1234 feat: add bucket\ndef5678 fix: policy update"
        runner = lambda cmd: output  # noqa: E731
        assert count_unapplied_tf_commits("deadbeef", git_runner=runner) == 2

    def test_returns_zero_when_no_commits(self) -> None:
        runner = lambda cmd: ""  # noqa: E731
        assert count_unapplied_tf_commits("deadbeef", git_runner=runner) == 0

    def test_returns_zero_on_empty_sha(self) -> None:
        assert count_unapplied_tf_commits("") == 0

    def test_returns_zero_on_git_exception(self) -> None:
        def _fail(cmd: list[str]) -> str:
            raise RuntimeError("git not available")

        assert count_unapplied_tf_commits("abc123", git_runner=_fail) == 0

    def test_unapplied_count_resolves_the_record_sha_through_the_commit_map(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        built = rw.build(tmp_path / "rewritten")
        monkeypatch.chdir(built.root)
        assert count_unapplied_tf_commits(built.old[-2]) == count_unapplied_tf_commits(built.new[-2]) == 1


class TestReadConvergenceRecord:
    def test_returns_parsed_json(self) -> None:
        import io
        import json

        payload = json.dumps({"status": "green", "commit_sha": "abc"}).encode()
        mock_s3 = MagicMock()
        mock_s3.get_object.return_value = {"Body": io.BytesIO(payload)}
        result = read_convergence_record(mock_s3)
        assert result == {"status": "green", "commit_sha": "abc"}

    def test_returns_none_on_no_such_key(self) -> None:
        from botocore.exceptions import ClientError

        error = ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "not found"}},
            "GetObject",
        )
        mock_s3 = MagicMock()
        mock_s3.get_object.side_effect = error
        assert read_convergence_record(mock_s3) is None


class TestReadConvergenceRecordReraise:
    def test_non_nosuchkey_error_propagates(self) -> None:
        from botocore.exceptions import ClientError

        err = ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "GetObject")
        s3 = MagicMock()
        s3.get_object.side_effect = err
        with pytest.raises(ClientError):
            read_convergence_record(s3)


class TestReadInfraErrorMarker:
    """Decision 154 / rec-2862: infra_error marker parsing -- absent and malformed markers."""

    def test_absent_when_no_infra_error_key(self) -> None:
        assert read_infra_error_marker({"status": "green"}) is None

    def test_absent_on_empty_record(self) -> None:
        assert read_infra_error_marker({}) is None

    def test_present_when_well_formed_dict(self) -> None:
        marker = {
            "routed_at": "2026-06-27T00:00:00Z",
            "run_url": "https://example.com/run/1",
            "commit_sha": "abc123",
            "failed_step": "tf_init",
        }
        rec = {"status": "green", "infra_error": marker}
        assert read_infra_error_marker(rec) == marker

    def test_malformed_string_marker_degrades_to_none(self) -> None:
        rec = {"status": "green", "infra_error": "not-a-dict"}
        assert read_infra_error_marker(rec) is None

    def test_malformed_list_marker_degrades_to_none(self) -> None:
        rec = {"status": "green", "infra_error": ["not", "a", "dict"]}
        assert read_infra_error_marker(rec) is None

    def test_malformed_int_marker_degrades_to_none(self) -> None:
        rec = {"status": "green", "infra_error": 42}
        assert read_infra_error_marker(rec) is None


def test_read_pending_codification_marker_degrades() -> None:
    """Decision 190: pending_codification marker parsing mirrors read_infra_error_marker's
    degrade-to-None contract -- absent or malformed markers read as 'no marker', never raise."""
    assert read_pending_codification_marker({"status": "green"}) is None
    assert read_pending_codification_marker({}) is None
    assert read_pending_codification_marker({"status": "green", "pending_codification": "not-a-dict"}) is None
    assert read_pending_codification_marker({"status": "green", "pending_codification": [1, 2]}) is None

    marker = {"first_seen": "2026-09-13T00:00:00Z", "last_seen": "2026-09-13T00:00:00Z", "run_url": "https://x/1"}
    rec = {"status": "green", "pending_codification": marker}
    assert read_pending_codification_marker(rec) == marker


class TestDeriveRedCause:
    """Decision 190 / Decision 142 one authority: mirrors scripts.ci.convergence_classify's
    stdlib twin and scripts.ci_rca.convergence_dedup's own drift_run_url discriminator."""

    def test_out_of_band_drift_when_drift_run_url_present(self) -> None:
        assert derive_red_cause({"drift_run_url": "https://x/drift-run"}) == "out_of_band_drift"

    def test_apply_failure_when_drift_run_url_absent(self) -> None:
        assert derive_red_cause({"commit_sha": "abc"}) == "apply_failure"
        assert derive_red_cause({}) == "apply_failure"


class TestCountUnappliedTfCommitsDefaultRunner:
    def test_default_runner_counts_commit_lines(self) -> None:
        completed = MagicMock(returncode=0, stdout="abc123\ndef456\n")
        with patch("scripts.convergence_health.record.subprocess.run", return_value=completed):
            assert count_unapplied_tf_commits("sha0") == 2

    def test_default_runner_returns_zero_on_failure(self) -> None:
        with patch("scripts.convergence_health.record.subprocess.run", side_effect=OSError("git missing")):
            assert count_unapplied_tf_commits("sha0") == 0
