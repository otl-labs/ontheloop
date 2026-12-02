"""Unit tests for scripts/executor/jsonl_store.py."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import scripts.executor.jsonl_store as store_mod
from scripts.executor.jsonl_store import (
    _atomic_write,
    _create_postmortem_recommendation,
    _reset_rec_status,
    load_all_recommendations,
    load_recommendation,
    update_recommendation_status,
)


def _write_recs(path: Path, entries: list[dict]) -> None:
    """Helper: write a list of dicts as JSONL to path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(e) + "\n" for e in entries)
    path.write_text(lines, encoding="utf-8")


class TestLoadRecommendation:
    """Tests for load_recommendation()."""

    def test_finds_matching_entry(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        _write_recs(recs, [{"id": "rec-001", "status": "open"}, {"id": "rec-002", "status": "done"}])
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-001")
        assert result is not None
        assert result["id"] == "rec-001"
        assert result["status"] == "open"

    def test_returns_none_when_not_found(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        _write_recs(recs, [{"id": "rec-001", "status": "open"}])
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-999")
        assert result is None

    def test_returns_none_when_file_missing(self, tmp_path: Path) -> None:
        recs = tmp_path / "missing.jsonl"
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-001")
        assert result is None

    def test_skips_comment_lines(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        recs.parent.mkdir(parents=True, exist_ok=True)
        recs.write_text(
            '# schema comment\n{"id": "rec-001", "status": "open"}\n',
            encoding="utf-8",
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-001")
        assert result is not None
        assert result["id"] == "rec-001"

    def test_skips_blank_lines(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        recs.parent.mkdir(parents=True, exist_ok=True)
        recs.write_text(
            '\n\n{"id": "rec-002", "status": "open"}\n',
            encoding="utf-8",
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-002")
        assert result is not None

    def test_skips_invalid_json_lines(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        recs.parent.mkdir(parents=True, exist_ok=True)
        recs.write_text(
            'NOT_JSON\n{"id": "rec-003", "status": "open"}\n',
            encoding="utf-8",
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-003")
        assert result is not None

    def test_last_entry_wins_for_duplicate_ids(self, tmp_path: Path) -> None:
        """When multiple entries share the same ID, the last one is returned."""
        recs = tmp_path / "recs.jsonl"
        _write_recs(
            recs,
            [
                {"id": "rec-010", "status": "open", "acceptance": "grep first file.py"},
                {"id": "rec-010", "status": "closed", "acceptance": "grep second file.py"},
            ],
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_recommendation("rec-010")
        assert result is not None
        assert result["acceptance"] == "grep second file.py"
        assert result["status"] == "closed"


class TestLoadAllRecommendations:
    """Tests for load_all_recommendations()."""

    def test_returns_dict_keyed_by_id(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        _write_recs(
            recs,
            [
                {"id": "rec-001", "status": "open"},
                {"id": "rec-002", "status": "done"},
            ],
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_all_recommendations()
        assert "rec-001" in result
        assert "rec-002" in result
        assert result["rec-001"]["status"] == "open"

    def test_returns_empty_dict_when_file_missing(self, tmp_path: Path) -> None:
        recs = tmp_path / "missing.jsonl"
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_all_recommendations()
        assert result == {}

    def test_skips_comment_and_blank_lines(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        recs.parent.mkdir(parents=True, exist_ok=True)
        recs.write_text(
            '# comment\n\nNOT JSON\n{"id": "rec-005", "status": "open"}\n',
            encoding="utf-8",
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_all_recommendations()
        assert list(result.keys()) == ["rec-005"]

    def test_last_entry_wins_for_duplicate_ids(self, tmp_path: Path) -> None:
        recs = tmp_path / "recs.jsonl"
        _write_recs(
            recs,
            [
                {"id": "rec-001", "status": "open"},
                {"id": "rec-001", "status": "done"},
            ],
        )
        with patch.object(store_mod, "RECS_JSONL", recs):
            result = load_all_recommendations()
        assert result["rec-001"]["status"] == "done"


class TestUpdateRecommendationStatus:
    """Tests for update_recommendation_status() -- delegates to ops_data_portal.update_rec."""

    def test_delegates_to_update_rec(self) -> None:
        """update_recommendation_status calls ops_data_portal.update_rec and returns its result."""
        with patch("scripts.ops_data_portal.update_rec", return_value=True) as mock_update:
            ok = update_recommendation_status("rec-001", {"status": "closed"})
        mock_update.assert_called_once_with("rec-001", {"status": "closed"})
        assert ok is True

    def test_propagates_false_result(self) -> None:
        """Returns False when update_rec returns False."""
        with patch("scripts.ops_data_portal.update_rec", return_value=False):
            ok = update_recommendation_status("rec-002", {"execution_result": "success"})
        assert ok is False

    def test_rejects_invalid_status(self) -> None:
        """Invalid status raises ValueError (checked inside update_rec)."""
        with patch(
            "scripts.ops_data_portal.update_rec",
            side_effect=ValueError("Invalid status 'done'"),
        ):
            with pytest.raises(ValueError, match="Invalid status"):
                update_recommendation_status("rec-001", {"status": "done"})


class TestAtomicWrite:
    """Tests for _atomic_write()."""

    def test_writes_content(self, tmp_path: Path) -> None:
        target = tmp_path / "output.jsonl"
        _atomic_write(target, '{"id": "rec-001"}\n')
        assert target.read_text(encoding="utf-8") == '{"id": "rec-001"}\n'

    def test_overwrites_existing_content(self, tmp_path: Path) -> None:
        target = tmp_path / "output.jsonl"
        target.write_text("old content", encoding="utf-8")
        _atomic_write(target, "new content\n")
        assert target.read_text(encoding="utf-8") == "new content\n"

    def test_no_temp_file_remains(self, tmp_path: Path) -> None:
        target = tmp_path / "output.jsonl"
        _atomic_write(target, "data\n")
        tmp_files = list(tmp_path.glob("*.tmp"))
        assert len(tmp_files) == 0

    def test_appends_trailing_newline_if_missing(self, tmp_path: Path) -> None:
        target = tmp_path / "output.jsonl"
        _atomic_write(target, "no newline")
        assert target.read_text(encoding="utf-8").endswith("\n")

    def test_retries_on_permission_error_succeeds_on_third_attempt(self, tmp_path: Path) -> None:
        """Verify retry logic succeeds after PermissionError on first two attempts."""
        target = tmp_path / "output.jsonl"
        call_count = [0]

        def mock_replace(self, other):
            call_count[0] += 1
            if call_count[0] < 3:
                raise PermissionError("File is in use")
            # On third call, do nothing (success)

        with patch.object(Path, "replace", mock_replace):
            _atomic_write(target, "data\n")
        assert call_count[0] == 3

    def test_raises_after_three_failed_permission_errors(self, tmp_path: Path) -> None:
        """Verify that OSError is raised after 3 failed PermissionError attempts."""
        target = tmp_path / "output.jsonl"

        def mock_replace(self, other):
            raise PermissionError("File is in use")

        with patch.object(Path, "replace", mock_replace):
            with pytest.raises(OSError, match="Failed to replace"):
                _atomic_write(target, "data\n")


class TestResetRecStatus:
    """Tests for _reset_rec_status() -- now delegates to ops_data_portal.update_rec."""

    def test_resets_status_to_open(self, tmp_path: Path) -> None:
        with patch("scripts.ops_data_portal.update_rec", return_value=True) as mock_update:
            _reset_rec_status("rec-001")
        mock_update.assert_called_once()
        call_updates = mock_update.call_args[0][1]
        assert call_updates["status"] == "open"

    def test_removes_failure_fields(self, tmp_path: Path) -> None:
        with patch("scripts.ops_data_portal.update_rec", return_value=True) as mock_update:
            _reset_rec_status("rec-001")
        call_updates = mock_update.call_args[0][1]
        # Each _FAILURE_FIELDS entry is set to None in the update dict
        from scripts.executor.jsonl_store import _FAILURE_FIELDS

        for f in _FAILURE_FIELDS:
            assert f in call_updates

    def test_silently_skips_on_error(self, tmp_path: Path) -> None:
        with patch("scripts.ops_data_portal.update_rec", side_effect=Exception("portal error")):
            _reset_rec_status("rec-001")  # must not raise

    def test_silently_skips_missing_rec(self, tmp_path: Path) -> None:
        with patch("scripts.ops_data_portal.update_rec", return_value=False):
            _reset_rec_status("rec-999")  # must not raise


class TestCreatePostmortemRecommendation:
    """Tests for _create_postmortem_recommendation() -- delegates to ops_data_portal.file_rec."""

    def test_appends_postmortem_entry(self, tmp_path: Path) -> None:
        with patch("scripts.ops_data_portal.file_rec", return_value="rec-999") as mock_file_rec:
            _create_postmortem_recommendation("rec-001", "agent/rec-001", ci_attempts=2)
        mock_file_rec.assert_called_once()
        call_fields = mock_file_rec.call_args[0][0]
        assert call_fields["source"] == "executor-postmortem"
        assert call_fields["status"] == "open"
        assert "rec-001" in call_fields["title"]

        # The composed acceptance string must itself pass the file_rec write-boundary lint
        # (require_discrimination=True) -- code-review finding: this call site's acceptance
        # was widened to a chained assertion specifically to keep clearing that boundary.
        from scripts.executor.acceptance_lint import lint_acceptance_command

        lint_ok, lint_msg = lint_acceptance_command(call_fields["acceptance"], require_discrimination=True)
        assert lint_ok, lint_msg

    def test_silently_skips_on_portal_error(self, tmp_path: Path) -> None:
        with patch("scripts.ops_data_portal.file_rec", side_effect=Exception("portal error")):
            _create_postmortem_recommendation("rec-001", "agent/rec-001", ci_attempts=1)
            # must not raise

    def test_dedupes_when_open_postmortem_exists(self, tmp_path: Path) -> None:
        existing = {
            "id": "rec-529",
            "status": "open",
            "source": "executor-postmortem",
            "title": "Investigate executor failure for rec-001",
            "context": "Executor failed for rec-001.",
        }
        with (
            patch("scripts.ops_data_portal.find_open_postmortem_for", return_value=existing),
            patch("scripts.ops_data_portal.update_rec", return_value=True) as mock_update,
            patch("scripts.ops_data_portal.file_rec") as mock_file_rec,
        ):
            _create_postmortem_recommendation("rec-001", "agent/rec-001", ci_attempts=2)

        mock_update.assert_called_once()
        update_id, update_fields = mock_update.call_args[0]
        assert update_id == "rec-529"
        assert "; attempt 2 at " in update_fields["context"]
        assert "last_updated_timestamp" in update_fields
        mock_file_rec.assert_not_called()

    def test_files_new_when_no_open_postmortem_exists(self, tmp_path: Path) -> None:
        with (
            patch("scripts.ops_data_portal.find_open_postmortem_for", return_value=None),
            patch("scripts.ops_data_portal.file_rec", return_value="rec-999") as mock_file_rec,
        ):
            _create_postmortem_recommendation("rec-001", "agent/rec-001", ci_attempts=1)

        mock_file_rec.assert_called_once()
        call_fields = mock_file_rec.call_args[0][0]
        assert call_fields["source"] == "executor-postmortem"
        assert "rec-001" in call_fields["title"]


class TestS3Backend:
    """Tests for S3 backend in load_recommendation() and load_all_recommendations()."""

    def test_load_recommendation_uses_s3_when_backend_s3(self) -> None:
        """load_recommendation() returns entry from S3 when S3 backend is active.

        jsonl_store.py does `from scripts.s3_log_store import get_backend, read_jsonl` --
        both names are bound directly in jsonl_store's own module namespace, so the mock target
        for load_recommendation()/load_all_recommendations() (defined in jsonl_store.py) is
        store_mod (jsonl_store), never s3_mod (s3_log_store) itself. Patching s3_mod.get_backend
        left the real, unpatched get_backend() in control -- which under the fast tier's
        requirements-fast.txt (boto3 deliberately excluded, _BOTO3_AVAILABLE=False) always
        returns 'local' regardless of S3_LOG_BUCKET, so this test only passed by accident on a
        dev venv with boto3 installed and failed for real under CI's fast-tier pr-validate.
        Fixed to mirror test_load_recommendation_last_wins_s3's already-correct store_mod
        pattern below.
        """
        s3_entries = [{"id": "rec-001", "status": "open"}, {"id": "rec-002", "status": "closed"}]
        with (
            patch.object(store_mod, "get_backend", return_value="s3"),
            patch.object(store_mod, "read_jsonl", return_value=s3_entries),
        ):
            result = load_recommendation("rec-001")
        assert result is not None
        assert result["id"] == "rec-001"

    def test_load_recommendation_returns_none_for_missing_s3_entry(self) -> None:
        """load_recommendation() returns None when rec not in S3."""
        s3_entries = [{"id": "rec-001", "status": "open"}]
        with (
            patch.object(store_mod, "get_backend", return_value="s3"),
            patch.object(store_mod, "read_jsonl", return_value=s3_entries),
        ):
            result = load_recommendation("rec-999")
        assert result is None

    def test_load_all_recommendations_uses_s3_when_backend_s3(self) -> None:
        """load_all_recommendations() returns dict from S3 when S3 backend is active.

        See test_load_recommendation_uses_s3_when_backend_s3's docstring for why the mock
        target must be store_mod (scripts.executor.jsonl_store), not s3_mod (scripts.s3_log_store).
        """
        s3_entries = [
            {"id": "rec-001", "status": "open"},
            {"id": "rec-002", "status": "closed"},
        ]
        with (
            patch.object(store_mod, "get_backend", return_value="s3"),
            patch.object(store_mod, "read_jsonl", return_value=s3_entries),
        ):
            result = load_all_recommendations()
        assert "rec-001" in result
        assert "rec-002" in result
        assert result["rec-001"]["status"] == "open"

    def test_load_recommendation_last_wins_s3(self) -> None:
        """load_recommendation() returns last matching entry from S3 when duplicate IDs exist."""
        s3_entries = [
            {"id": "rec-005", "status": "open", "acceptance": "grep first file.py"},
            {"id": "rec-005", "status": "closed", "acceptance": "grep second file.py"},
        ]
        with patch.object(store_mod, "get_backend", return_value="s3"):
            with patch.object(store_mod, "read_jsonl", return_value=s3_entries):
                result = load_recommendation("rec-005")
        assert result is not None
        assert result["acceptance"] == "grep second file.py"
        assert result["status"] == "closed"


class TestGetNextRecIdRetired:
    """get_next_rec_id() is retired (Decision 84 I-2): the ducklake_writer owns the rec-NNN keyspace."""

    def test_warns_and_raises(self) -> None:
        with pytest.warns(DeprecationWarning, match="ducklake_writer"):
            with pytest.raises(RuntimeError, match="retired"):
                store_mod.get_next_rec_id()
