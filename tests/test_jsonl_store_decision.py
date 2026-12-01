"""Tests for Decision Pydantic model and reader API in scripts/executor/jsonl_store.py."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from scripts.executor.jsonl_store import load_all_decisions, load_decision

_VALID_DECISION = {
    "id": "dec-072",
    "decision_id": 72,
    "title": "Test Decision",
    "status": "Decided",
    "created_timestamp": "2026-05-13T12:00:00Z",
    "last_updated_timestamp": "2026-05-13T12:00:00Z",
}


class TestLoadDecision:
    """Tests for load_decision() (D8)."""

    def test_load_by_string_id(self, tmp_path: Path) -> None:
        """load_decision('dec-072') returns matching entry."""
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(json.dumps(_VALID_DECISION) + "\n", encoding="utf-8")
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_decision("dec-072")
        assert result is not None
        assert result["id"] == "dec-072"

    def test_load_by_int_id(self, tmp_path: Path) -> None:
        """load_decision(72) resolves to dec-072."""
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(json.dumps(_VALID_DECISION) + "\n", encoding="utf-8")
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_decision(72)
        assert result is not None
        assert result["id"] == "dec-072"

    def test_load_last_wins(self, tmp_path: Path) -> None:
        """When the same id appears twice, the last entry wins."""
        first = {**_VALID_DECISION, "title": "First version"}
        second = {**_VALID_DECISION, "title": "Second version"}
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(
            json.dumps(first) + "\n" + json.dumps(second) + "\n",
            encoding="utf-8",
        )
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_decision("dec-072")
        assert result is not None
        assert result["title"] == "Second version"

    def test_load_not_found_returns_none(self, tmp_path: Path) -> None:
        """load_decision returns None when id is absent."""
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(json.dumps(_VALID_DECISION) + "\n", encoding="utf-8")
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_decision("dec-999")
        assert result is None

    def test_load_file_not_found_returns_none(self, tmp_path: Path) -> None:
        """load_decision returns None when JSONL file is absent."""
        missing = tmp_path / "missing.jsonl"
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", missing):
            result = load_decision("dec-001")
        assert result is None

    def test_load_skips_blank_and_comment_lines(self, tmp_path: Path) -> None:
        """Blank and comment lines in JSONL are skipped."""
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(
            "# comment\n\n" + json.dumps(_VALID_DECISION) + "\n",
            encoding="utf-8",
        )
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_decision("dec-072")
        assert result is not None


class TestLoadAllDecisions:
    """Tests for load_all_decisions() (D8)."""

    def test_load_all_keyed_by_id(self, tmp_path: Path) -> None:
        """load_all_decisions returns dict keyed by id."""
        entry2 = {**_VALID_DECISION, "id": "dec-073", "decision_id": 73, "title": "Second"}
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(
            json.dumps(_VALID_DECISION) + "\n" + json.dumps(entry2) + "\n",
            encoding="utf-8",
        )
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_all_decisions()
        assert "dec-072" in result
        assert "dec-073" in result
        assert result["dec-072"]["title"] == _VALID_DECISION["title"]

    def test_load_all_empty_on_missing_file(self, tmp_path: Path) -> None:
        """load_all_decisions returns empty dict when file is absent."""
        missing = tmp_path / "missing.jsonl"
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", missing):
            result = load_all_decisions()
        assert result == {}

    def test_load_all_last_wins(self, tmp_path: Path) -> None:
        """load_all_decisions uses last-wins semantics for duplicate ids."""
        first = {**_VALID_DECISION, "title": "First"}
        second = {**_VALID_DECISION, "title": "Second"}
        jsonl = tmp_path / ".decisions-index.jsonl"
        jsonl.write_text(
            json.dumps(first) + "\n" + json.dumps(second) + "\n",
            encoding="utf-8",
        )
        with patch("scripts.executor.jsonl_store.DECISIONS_JSONL", jsonl):
            result = load_all_decisions()
        assert result["dec-072"]["title"] == "Second"
