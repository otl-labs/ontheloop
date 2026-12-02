"""Unit tests for src/data/handlers/findings_processor_handler.py."""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import src.data.handlers.findings_processor_handler as proc_mod
from scripts.lambda_manifest import load, stage_bundle
from src.data.handlers.findings_processor_handler import handler

_ROOT = Path(__file__).resolve().parents[1]
_SMOKE_KEYS = {"unified_count", "new_rec_count", "duplicate_count", "queue_entries_written", "skipped_comparison"}
_QUEUE_KEY = "priority-queue/.priority-queue.jsonl"


@pytest.fixture(autouse=True)
def _local_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every local-mode run out of the repo's logs/ tree and free of ambient PAT or bucket settings."""
    monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
    monkeypatch.delenv("GITHUB_PAT", raising=False)
    monkeypatch.delenv("GITHUB_PAT_SECRET_ARN", raising=False)
    logs = tmp_path / "logs"
    logs.mkdir()
    with patch("scripts.s3_log_store._LOGS_DIR", logs):
        yield logs


class TestHandlerStep1DeterministicUnion:
    """Tests for the deterministic union step."""

    def test_unifies_all_findings_local(self, _local_logs: Path) -> None:
        findings = [{"title": "stale doc", "source": "doc-freshness/ts"}]

        with patch("scripts.s3_log_store.read_all_agent_findings", return_value=findings):
            result = handler({}, None)

        assert result["unified_count"] == 1
        unified_path = _local_logs / "findings" / "unified.jsonl"
        assert unified_path.exists()
        data = json.loads(unified_path.read_text(encoding="utf-8").strip())
        assert data["title"] == "stale doc"

    def test_skips_comparison_when_no_pat(self) -> None:
        with patch("scripts.s3_log_store.read_all_agent_findings", return_value=[]):
            result = handler({}, None)

        assert result["skipped_comparison"] is True
        assert result["new_rec_count"] == 0


class TestHandlerPriorityQueueRouting:
    """Tests for priority-queue-entry extraction and routing."""

    def test_priority_queue_entries_routed_to_overwrite_jsonl(self) -> None:
        """Findings with type priority-queue-entry are written via overwrite_jsonl."""
        queue_entry = {"type": "priority-queue-entry", "rank": 1, "rec_id": "rec-001", "status": "queued"}
        written_calls: list = []

        def capture_overwrite(key: str, entries: list) -> bool:
            written_calls.append((key, entries))
            return True

        with (
            patch("scripts.s3_log_store.read_all_agent_findings", return_value=[queue_entry]),
            patch("scripts.s3_log_store.overwrite_jsonl", side_effect=capture_overwrite),
        ):
            handler({}, None)

        assert len(written_calls) == 1
        key, entries = written_calls[0]
        assert key == _QUEUE_KEY
        assert entries == [queue_entry]

    def test_normal_findings_unaffected_by_queue_routing(self) -> None:
        """Findings without type priority-queue-entry continue through the existing path."""
        normal_finding = {"type": "cluster", "title": "Some cluster finding"}
        overwrite_calls: list = []

        with (
            patch("scripts.s3_log_store.read_all_agent_findings", return_value=[normal_finding]),
            patch("scripts.s3_log_store.overwrite_jsonl", side_effect=lambda k, e: overwrite_calls.append((k, e)) or True),
        ):
            result = handler({}, None)

        assert result["unified_count"] == 1
        assert result["queue_entries_written"] == 0
        assert overwrite_calls == []

    def test_mixed_findings_correctly_split(self) -> None:
        """Mixed findings: queue entries routed, the remainder unified."""
        queue_entry = {"type": "priority-queue-entry", "rank": 1, "rec_id": "rec-001", "status": "queued"}
        normal_entry = {"type": "root-cause-rec", "title": "Fix something"}

        with (
            patch("scripts.s3_log_store.read_all_agent_findings", return_value=[queue_entry, normal_entry]),
            patch("scripts.s3_log_store.overwrite_jsonl", return_value=True),
        ):
            result = handler({}, None)

        assert result["unified_count"] == 1
        assert result["queue_entries_written"] == 1


class TestHandlerComparisonStep:
    """The comparison step is gone; the handler never calls a model."""

    def test_comparison_skipped_when_pat_unavailable(self) -> None:
        with (
            patch("scripts.s3_log_store.read_all_agent_findings", return_value=[]),
            patch("scripts.llm.github_models_client.chat_completion") as mock_chat,
        ):
            result = handler({}, None)

        mock_chat.assert_not_called()
        assert result.get("skipped_comparison") is True


def _imported_modules(source: str) -> set[str]:
    mods: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            mods.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.add(node.module)
            mods.update(f"{node.module}.{alias.name}" for alias in node.names)
    return mods


def test_rec_append_step_is_retired(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a PAT present the handler neither compares nor appends and returns the five-key dict."""
    monkeypatch.setenv("GITHUB_PAT", "dummy-token")
    finding = {"type": "cluster", "title": "A normal finding"}

    with (
        patch("scripts.s3_log_store.read_all_agent_findings", return_value=[finding]),
        patch("scripts.llm.github_models_client.chat_completion") as mock_chat,
        patch("scripts.s3_log_store.read_jsonl") as mock_read,
        patch("scripts.s3_log_store.append_jsonl") as mock_append,
    ):
        result = handler({}, None)

    mock_chat.assert_not_called()
    mock_append.assert_not_called()
    mock_read.assert_not_called()
    assert result == {
        "unified_count": 1,
        "new_rec_count": 0,
        "duplicate_count": 0,
        "queue_entries_written": 0,
        "skipped_comparison": True,
    }


def test_result_matches_deployed_smoke_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_LOG_BUCKET", "test-bucket")
    queue_entry = {"type": "priority-queue-entry", "rank": 1}
    normal = {"type": "cluster", "title": "n"}
    s3 = MagicMock()
    clients: list[str] = []

    def fake_client(service: str, **_: object) -> MagicMock:
        clients.append(service)
        return s3

    with (
        patch("scripts.s3_log_store.read_all_agent_findings", return_value=[queue_entry, normal]),
        patch("scripts.s3_log_store.overwrite_jsonl", return_value=True) as mock_overwrite,
        patch("boto3.client", side_effect=fake_client),
    ):
        result = handler({}, None)

    body = s3.put_object.call_args.kwargs["Body"].decode("utf-8")
    assert [json.loads(line) for line in body.splitlines()] == [normal]
    mock_overwrite.assert_called_once_with(_QUEUE_KEY, [queue_entry])
    assert clients and set(clients) == {"s3"}
    assert set(result) == _SMOKE_KEYS
    assert result["unified_count"] == 1
    assert result["queue_entries_written"] == 1
    assert result["skipped_comparison"] is True


def test_unified_write_failure_is_logged_not_raised(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("S3_LOG_BUCKET", "test-bucket")
    s3 = MagicMock()
    s3.put_object.side_effect = RuntimeError("boom")

    with (
        patch("scripts.s3_log_store.read_all_agent_findings", return_value=[{"title": "n"}]),
        patch("boto3.client", return_value=s3),
        caplog.at_level(logging.ERROR, logger=proc_mod.logger.name),
    ):
        result = handler({}, None)

    assert any(r.levelno == logging.ERROR and "unified.jsonl" in r.getMessage() for r in caplog.records)
    assert set(result) == _SMOKE_KEYS
    assert result["unified_count"] == 1


def test_handler_has_no_comparison_surface() -> None:
    for name in ("_get_github_pat", "_load_compare_prompt", "_next_agent_rec_id", "_AGENT_RECS_KEY"):
        assert not hasattr(proc_mod, name), name
    imported = _imported_modules(Path(proc_mod.__file__).read_text(encoding="utf-8"))
    banned = [m for m in imported if m.split(".")[:2] in (["scripts", "executor"], ["scripts", "llm"])]
    assert banned == []


def test_handler_first_party_imports_are_bundled(tmp_path: Path) -> None:
    manifest = load(_ROOT / "src" / "lambdas" / "data-pipeline" / "manifest.yaml")
    stage_bundle(manifest, tmp_path, skip_pip=True)
    imported = _imported_modules(Path(proc_mod.__file__).read_text(encoding="utf-8"))
    first_party = {m for m in imported if m.split(".")[0] in ("scripts", "src")}
    assert first_party
    missing = []
    for mod in sorted(first_party):
        base = tmp_path.joinpath(*mod.split("."))
        parent = tmp_path.joinpath(*mod.split(".")[:-1])
        if not (base.with_suffix(".py").is_file() or (base / "__init__.py").is_file() or parent.with_suffix(".py").is_file()):
            missing.append(mod)
    assert missing == []
