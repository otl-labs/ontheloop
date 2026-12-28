"""scripts.personas.telemetry_rows: exit codes, atomic write, equality with map_run, no writer imports."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from scripts.personas import telemetry_rows as entry
from src.turn_capture import litellm_producer as lp
from tests.fixtures.turn_capture_litellm_cases import HOST_RUN, LITELLM_BUILDERS, load_litellm_case

ROOT = Path(__file__).resolve().parents[2]


def _run(tmp_path, events, host=HOST_RUN, extra=()):
    events_path = tmp_path / "events.json"
    events_path.write_text(events if isinstance(events, str) else json.dumps(events), encoding="utf-8")
    host_path = tmp_path / "host-run.json"
    if host is not None:
        host_path.write_text(host, encoding="utf-8")
    out = tmp_path / "rows.json"
    code = entry.main(["--events", str(events_path), "--host-run", str(host_path), "--out", str(out), *extra])
    return code, out


def _events(name="single_call.json"):
    return json.loads(load_litellm_case(name)[0]["events.json"])


def test_exit_0_writes_the_rows_file_equal_to_map_run(tmp_path):
    code, out = _run(tmp_path, _events("fail_over_probe.json"))
    assert code == 0 and not Path(f"{out}.tmp").exists()
    document = json.loads(out.read_text(encoding="utf-8"))
    mapped = lp.map_run(_events("fail_over_probe.json"), HOST_RUN.encode())
    assert isinstance(mapped, lp.Mapped)
    assert document == entry.rows_document(mapped) | {"batches": document["batches"]}
    assert [b["table"] for b in document["batches"]] == ["telemetry_observations", "telemetry_agents", "telemetry_sessions"]
    assert document["batches"] == entry.rows_document(mapped)["batches"]
    assert (document["producer"], document["parser_version"], document["producer_version"]) == ("litellm", 3, "litellm-3")
    stamp = document["batches"][2]["rows"][0]["event_timestamp"]
    assert stamp.endswith("Z") and len(stamp.split(".")[1]) == 4 and stamp.startswith("2026-")


def test_exit_2_unreadable_and_wrong_schema(tmp_path, capsys):
    code, out = _run(tmp_path, "not json")
    assert code == 2 and not out.exists()
    old = _events()
    old["header"]["schema"] = 1
    code, out = _run(tmp_path, old)
    assert code == 2 and not out.exists() and "refused" in capsys.readouterr().err


def test_exit_3_deferred_writes_nothing(tmp_path, capsys):
    code, out = _run(tmp_path, _events(), host=None)
    assert code == 3 and not out.exists() and not Path(f"{out}.tmp").exists()
    assert capsys.readouterr().err.count("\n") == 1


def test_exit_4_halt_writes_nothing(tmp_path):
    events = _events()
    events["header"]["started_at_ms"] += 10**9
    code, out = _run(tmp_path, events)
    assert code == 4 and not out.exists() and not Path(f"{out}.tmp").exists()


def test_every_case_maps_through_the_entry(tmp_path):
    for name in LITELLM_BUILDERS:
        assert _run(tmp_path, _events(name))[0] == 0, name


def test_entry_imports_no_writer_or_network_module():
    tree = ast.parse((ROOT / "scripts/personas/telemetry_rows.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    banned = (
        "boto3",
        "botocore",
        "urllib.request",
        "http.client",
        "ssl",
        "socket",
        "src.telemetry.append",
        "src.telemetry_client",
    )
    assert not [n for n in names if n in banned or "writer" in n or "append" in n], names


def test_rows_document_never_carries_transcripts():
    from scripts.personas import telemetry_send

    sendable = {name for name, _ in telemetry_send.TABLES}
    for name in LITELLM_BUILDERS:
        mapped = lp.map_run(_events(name), HOST_RUN.encode())
        assert isinstance(mapped, lp.Mapped)
        tables = {batch["table"] for batch in entry.rows_document(mapped)["batches"]}
        assert tables <= sendable and "telemetry_transcripts" not in tables, name
    assert "telemetry_transcripts" not in sendable


def test_rows_document_has_no_tool_output_identity(tmp_path):
    for name in ("tool_round_outcomes.json", "tool_round_with_repair.json"):
        files = load_litellm_case(name)[0]
        content = tmp_path / "content.jsonl"
        content.write_text(files["content.jsonl"], encoding="utf-8")
        code, out = _run(tmp_path, files["events.json"], extra=["--content", str(content)])
        assert code == 0
        batches = json.loads(out.read_text(encoding="utf-8"))["batches"]
        calls = [r for r in batches[0]["rows"] if r["observation_type"] == "tool_call"]
        assert any(json.loads(r["metadata"]).get("outcome_basis") == "text" for r in calls), name
        assert not any({"output_bytes", "output_sha256", "output_lines"} & set(r) for r in calls), name


@pytest.mark.parametrize("bytes_", [None, b"\xff\xfe"])
def test_an_unreadable_content_file_maps_on_the_events_basis(tmp_path, bytes_):
    files = load_litellm_case("tool_round_outcomes.json")[0]
    content = tmp_path / "content.jsonl"
    if bytes_ is not None:
        content.write_bytes(bytes_)
    code, out = _run(tmp_path, files["events.json"], extra=["--content", str(content)])
    assert code == 0
    rows = json.loads(out.read_text(encoding="utf-8"))["batches"][0]["rows"]
    bases = {json.loads(r["metadata"]).get("outcome_basis") for r in rows if r.get("event_kind") == "close"}
    assert bases == {"events"}
