"""scripts.personas.local_run: exit codes, off switches, typed failures, re-send and read-back, with no subprocess."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.personas import local_run
from scripts.telemetry_capture.transport import Budget, CaptureUnavailable, encode
from src.telemetry.request import RequestError, parse_append_request
from src.turn_capture.litellm_producer import Mapped, Refused
from tests.fixtures.telemetry_append_fakes import shapes

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures/turn_capture/golden/litellm_transcripts/tool_round_with_repair.json"

HOST_RUN = {
    "schema_version": 1,
    "project_ref": "example/project",
    "agent": "plan-critique",
    "content_policy": "full",
    "host": {"kind": "local", "runtime": "local_container", "run_id": "1" * 32},
}
ARGV = ["--image", "i", "--persona", "p", "--input", "in.json", "--project-ref", "example/project", "--agent", "a"]


class Writer:
    put = None

    def __init__(self) -> None:
        self.budget = Budget.start(60)
        self.status = 200
        self.rows: dict[str, dict[str, Any]] = {}
        self.sent: list[tuple[str, int]] = []

    def invoke(self, payload: dict[str, Any]) -> tuple[int, Any]:
        if self.status != 200:
            return self.status, {"error_type": "boom"}
        if payload["action"] == "telemetry_probe":
            return 200, {"grain_counts": {table: {"rows": len(rows)} for table, rows in self.rows.items()}}
        try:
            parse_append_request(json.loads(encode(payload)), shapes())
        except RequestError as exc:
            return 400, {"error_type": exc.error_type}
        for batch in payload["batches"]:
            self.sent.append((batch["table"], len(batch["rows"])))
            held = self.rows.setdefault(batch["table"], {})
            held.update({json.dumps(row, sort_keys=True, default=str): row for row in batch["rows"]})
        return 200, {"ok": True, "tables": {}}

    invoke_once = invoke


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> Writer:
    fake = Writer()
    protocol = SimpleNamespace(max_items=10, inline_threshold_bytes=65536, cap_bytes=1000000)
    monkeypatch.setattr(local_run, "make_client", lambda *a, **k: fake)
    monkeypatch.setattr(local_run, "_describe", lambda client: (protocol, "catalog"))
    monkeypatch.setattr(local_run.switch, "read_repo_file", lambda root, rel: ("enabled: true\n", "test"))
    for name in ("OTL_TURN_CAPTURE", "GITHUB_ACTIONS", "CLAUDE_CODE_REMOTE"):
        monkeypatch.delenv(name, raising=False)
    return fake


def _write(out: Path, *, content: bool = True) -> None:
    case = json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"][0]
    out.mkdir(parents=True, exist_ok=True)
    (out / "events.json").write_text(json.dumps(case["events"]), encoding="utf-8")
    (out / "host_run.json").write_text(json.dumps(HOST_RUN), encoding="utf-8")
    (out / "result.json").write_text("{}\n", encoding="utf-8")
    if content:
        (out / "content.jsonl").write_text(case["content"], encoding="utf-8")


def _host(monkeypatch: pytest.MonkeyPatch, out: Path, code: int = 0, *, content: bool = True) -> None:
    def main(argv: list[str]) -> int:
        _write(out, content=content)
        return code

    monkeypatch.setattr(local_run.cli, "main", main)


def _status(out: Path) -> str:
    return (out / "delivery_status.txt").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(("host", "answer", "code"), [(0, 200, 0), (0, 500, 5), (4, 200, 4), (4, 500, 4)])
def test_exit_code_is_the_hosts_unless_only_delivery_failed(
    writer: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: int, answer: int, code: int
) -> None:
    out = tmp_path / "out"
    _host(monkeypatch, out, host)
    writer.status = answer
    assert local_run.main([*ARGV, "--out", str(out)]) == code
    assert _status(out).split()[0] == ("delivered" if answer == 200 else "failed")
    assert (out / "result.json").read_text(encoding="utf-8") == "{}\n"


@pytest.mark.parametrize(
    ("env", "switch_file", "status", "code"),
    [
        ({"OTL_TURN_CAPTURE": "off"}, "enabled: true\n", "off environment", 0),
        ({"GITHUB_ACTIONS": "true"}, "enabled: true\n", "off github_actions", 0),
        ({}, "enabled: false\n", "off capture_switch", 0),
        ({}, None, "failed capture_switch_unreadable", 5),
        ({}, "enabled: maybe\n", "failed capture_switch_unreadable", 5),
    ],
)
def test_only_a_deliberate_switch_is_off(
    writer: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    env: dict[str, str], switch_file: str | None, status: str, code: int,
) -> None:  # fmt: skip
    out = tmp_path / "out"
    _host(monkeypatch, out)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(local_run.switch, "read_repo_file", lambda root, rel: (switch_file, "test"))
    assert local_run.main([*ARGV, "--out", str(out)]) == code
    assert (_status(out), writer.sent) == (status, [])
    assert f"LOCAL_PERSONA_DELIVERY {status}" in capsys.readouterr().err
    assert local_run.main(["--resend", str(out)]) == 0 and _status(out).startswith("delivered ")


def test_a_lost_transcript_sends_the_other_tables_and_fails(
    writer: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    _host(monkeypatch, out, content=False)
    assert local_run.main([*ARGV, "--out", str(out)]) == 5
    assert _status(out) == "failed transcripts_content_absent"
    assert set(writer.rows) == {"telemetry_observations", "telemetry_agents", "telemetry_sessions"}


def test_a_failed_delivery_is_typed_then_resent_and_read_back(
    writer: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    _host(monkeypatch, out)

    def refuse(*args: Any, **kwargs: Any) -> None:
        assert _status(out) == "failed interrupted"
        raise CaptureUnavailable("no_credentials")

    with monkeypatch.context() as patch:
        patch.setattr(local_run, "make_client", refuse)
        assert local_run.main([*ARGV, "--out", str(out)]) == 5
        assert _status(out) == "failed no_credentials"
        assert local_run.main(["--check", str(out)]) == 5
    assert local_run.main(["--check", str(out)]) == 5
    assert local_run.main(["--resend", str(out)]) == 0
    assert _status(out).startswith("delivered rows=")
    held = {table: len(rows) for table, rows in writer.rows.items()}
    assert local_run.main(["--resend", str(out)]) == 0
    assert {table: len(rows) for table, rows in writer.rows.items()} == held
    capsys.readouterr()
    assert local_run.main(["--check", str(out)]) == 0
    assert "LOCAL_PERSONA_CHECK runs=1 delivered=1 not_delivered=0" in capsys.readouterr().out
    assert local_run.main(["--check", str(out), str(tmp_path / "gone")]) == 5


def test_a_refused_run_delivers_nothing_already_in_the_directory(
    writer: Writer, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    _write(out)
    assert local_run.main([*ARGV, "--out", str(out)]) == 2
    assert writer.sent == [] and not (out / "delivery_status.txt").exists()
    assert "not an empty directory" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "text", "status"),
    [
        ("host_run.json", "{}", "failed bad_sidecar"),
        ("events.json", "null", "failed no_events"),
        ("events.json", '{"schema_version": 999}', "failed events_"),
    ],
)
def test_evidence_the_mapper_will_not_take_is_a_typed_failure(
    writer: Writer, tmp_path: Path, name: str, text: str, status: str
) -> None:
    out = tmp_path / "out"
    _write(out)
    (out / name).write_text(text, encoding="utf-8")
    assert local_run.main(["--resend", str(out)]) == 5
    assert _status(out).startswith(status) and writer.sent == []


def test_a_refused_transcript_mapping_is_a_failure_never_delivered_empty(
    writer: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    _write(out)
    monkeypatch.setattr(local_run, "map_transcripts", lambda *a: Refused("bad"))
    assert local_run.main(["--resend", str(out)]) == 5
    assert _status(out) == "failed transcripts_refused" and writer.sent == []


@pytest.mark.parametrize(("content_status", "code"), [("absent", 0), ("oversize_or_unreadable", 5)])
def test_no_model_call_is_a_loss_only_when_the_log_was_not_simply_absent(
    writer: Writer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content_status: str, code: int
) -> None:
    out = tmp_path / "out"
    _write(out, content=False)
    (out / "content_status.txt").write_text(content_status + "\n", encoding="utf-8")
    real = local_run.map_run

    def no_calls(events: Any, sidecar: bytes) -> Any:
        mapped = real(events, sidecar)
        return Mapped([(table, [] if table == "telemetry_observations" else rows) for table, rows in mapped.batches])

    monkeypatch.setattr(local_run, "map_run", no_calls)
    assert local_run.main(["--resend", str(out)]) == code
    assert "telemetry_sessions" in writer.rows and (code == 0 or "telemetry_transcripts" not in writer.rows)


def test_a_directory_that_is_gone_fails_without_printing_the_fault(
    writer: Writer, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert local_run.main(["--resend", str(tmp_path / "gone")]) == 5
    err = capsys.readouterr().err
    assert "LOCAL_PERSONA_DELIVERY failed error_FileNotFoundError" in err and "No such file" not in err


def test_a_probe_that_fails_reads_as_not_delivered(writer: Writer, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out"
    _write(out)
    writer.status = 500
    assert local_run.main(["--check", str(out)]) == 5
    assert "out unreadable status_500" in capsys.readouterr().out
