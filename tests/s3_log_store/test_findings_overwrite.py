"""Tests for scripts/s3_log_store.py -- overwrite
concern (VERBATIM split from tests/test_s3_log_store.py, rec-2709 Wave 12).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import scripts.s3_log_store as store_mod
from scripts.s3_log_store import overwrite_jsonl


class TestOverwriteJsonl:
    """Tests for overwrite_jsonl()."""

    def test_local_write_creates_file_with_correct_content(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        entries = [{"rank": 1, "rec_id": "rec-001"}, {"rank": 2, "rec_id": "rec-002"}]
        with patch.object(store_mod, "_LOGS_DIR", log_dir):
            result = overwrite_jsonl("out.jsonl", entries)
        assert result is True
        lines = (log_dir / "out.jsonl").read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2
        assert json.loads(lines[0]) == {"rank": 1, "rec_id": "rec-001"}
        assert json.loads(lines[1]) == {"rank": 2, "rec_id": "rec-002"}

    def test_local_write_overwrites_existing_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        existing = log_dir / "out.jsonl"
        existing.write_text('{"rank": 99, "rec_id": "old"}\n', encoding="utf-8")
        monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        entries = [{"rank": 1, "rec_id": "rec-new"}]
        with patch.object(store_mod, "_LOGS_DIR", log_dir):
            result = overwrite_jsonl("out.jsonl", entries)
        assert result is True
        lines = existing.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0]) == {"rank": 1, "rec_id": "rec-new"}

    def test_local_write_empty_entries_creates_empty_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        with patch.object(store_mod, "_LOGS_DIR", log_dir):
            result = overwrite_jsonl("empty.jsonl", [])
        assert result is True
        assert (log_dir / "empty.jsonl").read_text(encoding="utf-8") == ""

    def test_s3_path_calls_put_object_with_correct_key_and_body(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("S3_LOG_BUCKET", "test-bucket")
        mock_client = MagicMock()
        entries = [{"rank": 1, "rec_id": "rec-001"}]
        with patch.object(store_mod, "_BOTO3_AVAILABLE", True):
            with patch.object(store_mod, "_get_s3_client", return_value=mock_client):
                result = overwrite_jsonl("priority-queue/.priority-queue.jsonl", entries)
        assert result is True
        mock_client.put_object.assert_called_once()
        call_kwargs = mock_client.put_object.call_args[1]
        assert call_kwargs["Bucket"] == "test-bucket"
        assert call_kwargs["Key"] == "priority-queue/.priority-queue.jsonl"
        body_text = call_kwargs["Body"].decode("utf-8")
        assert json.loads(body_text.strip()) == {"rank": 1, "rec_id": "rec-001"}

    def test_pytest_current_test_guard_skips_local_write(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        target = log_dir / "priority-queue" / ".priority-queue.jsonl"
        monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
        monkeypatch.setenv("PYTEST_CURRENT_TEST", "yes")
        with patch.object(store_mod, "_LOGS_DIR", log_dir):
            result = overwrite_jsonl("priority-queue/.priority-queue.jsonl", [{"rank": 1}])
        assert result is True
        assert not target.exists()
