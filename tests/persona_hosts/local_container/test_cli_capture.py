"""A local persona run on the stub provider and the docker shim, delivered through local_run to a fake writer (rec-6092)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.personas import local_run
from scripts.telemetry_capture.transport import Budget, encode
from src.telemetry.request import RequestError, parse_append_request
from tests.fixtures.telemetry_append_fakes import shapes
from tests.persona_hosts.local_capture_proof import SMALL, run_argv, stub_host

NO_CALL = SMALL.with_name("input_incomplete.json")

TABLES = {"telemetry_observations", "telemetry_agents", "telemetry_sessions", "telemetry_transcripts"}
FILES = {"content.jsonl", "content_status.txt", "events.json", "host_run.json", "result.json"}


class Writer:
    """A writer that refuses what the real request grammar refuses, and notes which of the run's files exist at each call."""

    put = None

    def __init__(self, out: Path) -> None:
        self.out, self.budget = out, Budget.start(60)
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self.present: list[set[str]] = []

    def invoke(self, payload: dict[str, Any]) -> tuple[int, Any]:
        self.present.append({p.name for p in self.out.iterdir()})
        try:
            parse_append_request(json.loads(encode(payload)), shapes())
        except RequestError as exc:
            return 400, {"error_type": exc.error_type}
        for batch in payload["batches"]:
            self.rows.setdefault(batch["table"], []).extend(batch["rows"])
        return 200, {"ok": True, "tables": {}}

    invoke_once = invoke


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: Path) -> tuple[int, str, Path, Writer]:
    out = tmp_path / "out"
    writer = Writer(out)
    protocol = SimpleNamespace(max_items=10, inline_threshold_bytes=65536, cap_bytes=1000000)
    monkeypatch.setattr(local_run, "make_client", lambda *a, **k: writer)
    monkeypatch.setattr(local_run, "_describe", lambda client: (protocol, "catalog"))
    monkeypatch.setattr(local_run, "off_reason", lambda environ, root: None)
    with stub_host(tmp_path) as host:
        for name, value in host.items():
            monkeypatch.setenv(name, value)
        code = local_run.main(run_argv(source, out))
    return code, (out / "delivery_status.txt").read_text(encoding="utf-8"), out, writer


def test_local_run_sends_rows_and_transcripts_after_the_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, status, _, writer = _run(tmp_path, monkeypatch, SMALL)
    assert (code, status) == (0, f"delivered rows={sum(map(len, writer.rows.values()))} blobs=0\n")
    assert set(writer.rows) == TABLES and all(writer.rows.values())
    assert writer.present and all(FILES <= names for names in writer.present)
    assert {row["purpose"] for row in writer.rows["telemetry_transcripts"]} >= {
        "system",
        "prompt",
        "tool_input",
        "tool_result",
    }


def test_a_run_that_called_no_model_is_delivered_with_no_transcript(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, status, out, writer = _run(tmp_path, monkeypatch, NO_CALL)
    assert (code, status) == (0, f"delivered rows={sum(map(len, writer.rows.values()))} blobs=0\n")
    assert set(writer.rows) == {"telemetry_agents", "telemetry_sessions"} and not (out / "content.jsonl").exists()
    (out / "content_status.txt").write_text("oversize_or_unreadable\n", encoding="utf-8")
    assert local_run.build(out)[3] == "content_absent"
