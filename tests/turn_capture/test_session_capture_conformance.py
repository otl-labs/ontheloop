"""The session_capture port's gating suite (Decision 300 cl.3, Decision 212 cl.1-2): every implemented adapter meets
every scenario of tests/fixtures/session_capture_scenarios.py or declares the fact its evidence cannot carry.
Credential-free, network-free."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from src.telemetry.append import prepare_batch
from src.turn_capture import litellm_producer as lp
from src.turn_capture import litellm_transcripts as lt
from src.turn_capture.host_run import parse_persona_host_run
from src.turn_capture.record_turn import record_turn
from src.turn_capture.transcript import MemTree
from tests.fixtures import session_capture_scenarios as sc
from tests.fixtures.telemetry_blob_fakes import as_written
from tests.fixtures.turn_capture_corpus import PROJECT, PROJECT_REF, TENANT
from tests.fixtures.turn_capture_ducklake import load_specs

ROOT = Path(__file__).resolve().parents[2]
Batches = list[tuple[str, list[dict[str, Any]]]]


@dataclass(frozen=True)
class Pass:
    batches: Batches
    next_cursor: Any
    diagnostics: dict[str, int]


def _transcript(evidence: dict[str, Any], cursor: Any, project_ref: str) -> Pass:
    done = record_turn(MemTree(evidence["files"]), cursor, project_ref=project_ref, session_final=evidence["ended"])
    return Pass(done.batches, done.next_cursor, done.diagnostics)


def _litellm(evidence: dict[str, Any], cursor: Any, project_ref: str) -> Pass:
    if cursor is not None:
        raise ValueError("litellm_events is a whole-run adapter and takes no cursor")
    host = parse_persona_host_run(evidence["host"])
    if host is None or host.project_ref != project_ref:
        raise ValueError("project_ref is not the host-run's")
    mapped = lp.map_run(evidence["events"], evidence["host"], evidence.get("content"))
    assert isinstance(mapped, lp.Mapped)
    done = lt.map_transcripts(evidence["events"], evidence["host"], evidence.get("content"))
    assert isinstance(done, lt.Transcripts)
    by_table = dict(mapped.batches)
    batches = [
        ("telemetry_observations", by_table["telemetry_observations"]),
        ("telemetry_transcripts", done.rows),
        ("telemetry_agents", by_table["telemetry_agents"]),
        ("telemetry_sessions", by_table["telemetry_sessions"]),
    ]
    return Pass(batches, None, dict(mapped.diagnostics + done.diagnostics))


ADAPTERS: dict[str, Callable[[dict[str, Any], Any, str], Pass]] = {
    "claude_code_transcript": _transcript,
    "litellm_events": _litellm,
}
STATEFUL = frozenset(name for name, stateful in sc.STATEFUL.items() if stateful)
CASES = [(adapter, scenario) for adapter in ADAPTERS for scenario in sc.SCENARIOS]


def _rows(batches: Batches, table: str) -> list[dict[str, Any]]:
    return [row for name, rows in batches for row in rows if name == table]


def project(batches: Batches, classes: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Reduce write batches to the scenario fact keys: root-entity open and close counts, model_call count and token sums,
    the set of observation types, and the content multiset (purpose, origin, text) over the stated classes."""
    sessions = _rows(batches, "telemetry_sessions")
    roots = {row["entity_ref"] for row in sessions if not row.get("parent_session_ref")}
    kinds = Counter(row["event_kind"] for row in sessions if row["entity_ref"] in roots)
    calls = [row for row in _rows(batches, "telemetry_observations") if row["observation_type"] == "model_call"]
    return {
        "session_open": kinds["open"],
        "session_close": kinds["close"],
        "model_calls": len(calls),
        "tokens": {token: sum(row[token] for row in calls) for token in sc.TOKENS},
        "observation_types": frozenset(row["observation_type"] for row in _rows(batches, "telemetry_observations")),
        "content": sorted(
            (
                (row["purpose"], None if row["purpose"] == "prompt" else row["origin"], row.get("content"))
                for row in _rows(batches, "telemetry_transcripts")
                if row["purpose"] in classes
            ),
            key=repr,
        ),
    }


def expected(scenario: str, gaps: frozenset[str]) -> dict[str, Any]:
    """A scenario's facts with the adapter's declared gaps removed."""
    facts = dict(sc.SCENARIOS[scenario])
    del facts["content_classes"]
    if "session_close" in gaps:
        del facts["session_close"]
    facts["observation_types"] = facts["observation_types"] - gaps
    return facts


def run(adapter: Callable[..., Pass], name: str, scenario: str) -> Pass:
    return adapter(sc.ENCODINGS[(name, scenario)](), None, PROJECT_REF)


def projection_problems(adapter: Callable[..., Pass], name: str, scenario: str) -> list[str]:
    """Facts the adapter's rows get wrong for a scenario; empty when it meets it."""
    facts = project(run(adapter, name, scenario).batches, sc.SCENARIOS[scenario]["content_classes"])
    want = expected(scenario, sc.GAPS[name])
    return [f"{key}: {facts.get(key)!r} != {value!r}" for key, value in want.items() if facts.get(key) != value]


def gap_problems(adapter: Callable[..., Pass], name: str) -> list[str]:
    """Declared gaps that are filled and undeclared facts that are missing, per scenario; empty when GAPS is exact."""
    declared = sc.GAPS[name]
    kinds = {"turn", "session_close", "tool_call"}
    problems = [f"undeclared gap kinds {sorted(declared - kinds)}"] if declared - kinds else []
    if {"turn", "session_close"} <= declared:
        problems.append("declares both turn and session_close")
    for scenario in sc.SCENARIOS:
        facts = project(run(adapter, name, scenario).batches)
        produced = set(facts["observation_types"]) | ({"session_close"} if facts["session_close"] else set())
        wanted = set(sc.SCENARIOS[scenario]["observation_types"]) | {"session_close"}
        problems += [f"{scenario}: declared gap {gap} is filled" for gap in sorted(declared & produced)]
        problems += [f"{scenario}: {gap} is missing and undeclared" for gap in sorted(wanted - produced - declared)]
    return problems


def _keyed(batches: Batches) -> dict[tuple[str, str], dict[str, Any]]:
    return {(table, row["external_ref"]): row for table, rows in batches for row in rows}


def _literal_prefix(name: str, prefix: dict[str, Any], full: dict[str, Any]) -> bool:
    if name == "litellm_events":
        head, whole = prefix["events"], full["events"]
        turns = len(head["turns"])
        lines, logged = prefix["content"].splitlines(), full["content"].splitlines()
        return (
            head["header"] == whole["header"]
            and head["turns"] == whole["turns"][:turns]
            and not head.get("end")
            and lines == logged[: len(lines)]
        )
    for path, text in prefix["files"].items():
        if path not in full["files"]:
            return False
        lines, whole = text.splitlines(), full["files"][path].splitlines()
        if lines != whole[: len(lines)]:
            return False
    return True


def incremental_problems(adapter: Callable[..., Pass], name: str) -> list[str]:
    """Cursor-leg failures: a prefix pass then a cursor pass must equal one full pass; empty when it does."""
    scenario = "two_calls"
    prefix, full = sc.PREFIXES[(name, scenario)](), sc.ENCODINGS[(name, scenario)]()
    if not _literal_prefix(name, prefix, full):
        return ["the prefix is not a literal prefix of the full evidence"]
    first = adapter(prefix, None, PROJECT_REF)
    if not any(r["observation_type"] == "model_call" for r in _rows(first.batches, "telemetry_observations")):
        return ["the prefix pass emits no model_call row"]
    if name in STATEFUL and first.next_cursor is None:
        return ["a stateful adapter returned no cursor, so the cursor leg would be vacuous"]
    second = adapter(full, first.next_cursor, PROJECT_REF)
    single = adapter(full, None, PROJECT_REF)
    problems = []
    if {**_keyed(first.batches), **_keyed(second.batches)} != _keyed(single.batches):
        problems.append("the two passes do not equal one full pass")
    if first.next_cursor is not None and set(_keyed(first.batches)) & set(_keyed(second.batches)):
        problems.append("the second pass re-emits keys of the first")
    return problems


def test_registry_matches_the_suite():
    ports = yaml.safe_load((ROOT / "docs/contracts/ports.yaml").read_text(encoding="utf-8"))["ports"]
    port = next(p for p in ports if p["id"] == "session_capture")
    implemented = {a["id"] for a in port["adapters"] if a["status"] == "implemented"}
    pending = {a["id"] for a in port["adapters"] if a["status"] == "pending"}
    assert set(ADAPTERS) == implemented
    assert not pending & set(ADAPTERS)
    assert port["oracle"]["kind"] == "harness"
    assert set(sc.GAPS) == implemented


@pytest.mark.parametrize(("name", "scenario"), CASES)
def test_every_adapter_meets_every_scenario(name, scenario):
    assert projection_problems(ADAPTERS[name], name, scenario) == []


@pytest.mark.parametrize("name", list(ADAPTERS))
def test_declared_gaps_are_exact(name):
    assert gap_problems(ADAPTERS[name], name) == []


@pytest.mark.parametrize(("name", "scenario"), CASES)
def test_rows_meet_the_envelope(name, scenario):
    specs = load_specs()
    content = specs["telemetry_transcripts"].rules.content
    assert content is not None
    done = run(ADAPTERS[name], name, scenario)
    for table, rows in done.batches:
        prepare_batch(specs[table], as_written(rows, content.threshold), tenant_id=TENANT, project_id=PROJECT)
        keys = [row["external_ref"] for row in rows]
        assert len(keys) == len(set(keys)), table
    assert done.batches[-1][0] == "telemetry_sessions"
    assert all(isinstance(v, int) and v >= 0 for v in done.diagnostics.values())


@pytest.mark.parametrize(("name", "scenario"), CASES)
def test_capture_is_deterministic(name, scenario):
    assert run(ADAPTERS[name], name, scenario).batches == run(ADAPTERS[name], name, scenario).batches


@pytest.mark.parametrize("name", list(ADAPTERS))
def test_incremental_capture_equals_full(name):
    assert incremental_problems(ADAPTERS[name], name) == []


def test_oracle_is_pinned():
    first = {"tokens_input": 100, "tokens_output": 20, "tokens_cache_read": 5, "tokens_cache_creation": 3}
    both = {"tokens_input": 150, "tokens_output": 30, "tokens_cache_read": 5, "tokens_cache_creation": 10}
    base = {"session_open": 1, "session_close": 1}
    assert sc.SCENARIOS == {
        "one_call": {
            **base,
            "model_calls": 1,
            "tokens": first,
            "observation_types": frozenset({"model_call", "turn"}),
            "content_classes": frozenset({"system", "prompt", "thinking", "response"}),
            "content": sorted(
                [
                    ("system", "harness", "You are the persona."),
                    ("prompt", None, "prompt 1"),
                    ("thinking", "agent", "pondering 1"),
                    ("response", "agent", "reply 1"),
                ],
                key=repr,
            ),
        },
        "two_calls": {
            **base,
            "model_calls": 2,
            "tokens": both,
            "observation_types": frozenset({"model_call", "turn"}),
            "content_classes": frozenset({"thinking", "response"}),
            "content": sorted(
                [
                    ("thinking", "agent", "pondering 1"),
                    ("response", "agent", "reply 1"),
                    ("thinking", "agent", "pondering 2"),
                    ("response", "agent", "reply 2"),
                ],
                key=repr,
            ),
        },
        "tool_round": {
            **base,
            "model_calls": 2,
            "tokens": both,
            "observation_types": frozenset({"model_call", "turn", "tool_call"}),
            "content_classes": frozenset({"system", "prompt", "thinking", "response", "tool_input", "tool_result"}),
            "content": sorted(
                [
                    ("system", "harness", "You are the persona."),
                    ("prompt", None, "prompt 1"),
                    ("thinking", "agent", "pondering 1"),
                    ("tool_input", "agent", '{"blob":"notes","mode":"lines"}'),
                    ("tool_result", "tool", "file text"),
                    ("response", "agent", "reply 2"),
                ],
                key=repr,
            ),
        },
    }
    assert {scenario for _, scenario in sc.PREFIXES} == {"two_calls"}
    assert sc.GAPS["claude_code_transcript"] == frozenset()
    assert sc.GAPS["litellm_events"] == frozenset({"turn"})
    assert sc.STATEFUL == {"claude_code_transcript": True, "litellm_events": False}


def test_adapter_statefulness_is_declared():
    ports = yaml.safe_load((ROOT / "docs/contracts/ports.yaml").read_text(encoding="utf-8"))["ports"]
    port = next(p for p in ports if p["id"] == "session_capture")
    implemented = {a["id"] for a in port["adapters"] if a["status"] == "implemented"}
    assert set(sc.STATEFUL) == implemented == set(ADAPTERS)
    assert all(type(value) is bool for value in sc.STATEFUL.values())
    assert STATEFUL == {name for name, stateful in sc.STATEFUL.items() if stateful}


def test_the_litellm_prefix_is_a_literal_log_prefix():
    prefix, full = sc.PREFIXES[("litellm_events", "two_calls")](), sc.ENCODINGS[("litellm_events", "two_calls")]()
    assert _literal_prefix("litellm_events", prefix, full)
    assert not _literal_prefix("litellm_events", {**prefix, "content": "{}\n"}, full)
    transcript = sc.PREFIXES[("claude_code_transcript", "two_calls")]()
    assert not _literal_prefix("claude_code_transcript", {"files": {"missing.jsonl": "x"}}, {"files": transcript["files"]})


def _drop_first_call(adapter):
    def wrapped(evidence, cursor, project_ref):
        done = adapter(evidence, cursor, project_ref)
        batches, dropped = [], False
        for table, rows in done.batches:
            kept = []
            for row in rows:
                if table == "telemetry_observations" and row["observation_type"] == "model_call" and not dropped:
                    dropped = True
                    continue
                kept.append(row)
            batches.append((table, kept))
        return Pass(batches, done.next_cursor, done.diagnostics)

    return wrapped


def _filter_observations(adapter, keep):
    def wrapped(evidence, cursor, project_ref):
        done = adapter(evidence, cursor, project_ref)
        batches = [(table, [r for r in rows if table != "telemetry_observations" or keep(r)]) for table, rows in done.batches]
        return Pass(batches, done.next_cursor, done.diagnostics)

    return wrapped


def _add_turn_row(adapter):
    def wrapped(evidence, cursor, project_ref):
        done = adapter(evidence, cursor, project_ref)
        batches = []
        for table, rows in done.batches:
            if table == "telemetry_observations":
                rows = [*rows, {**next(r for r in rows if r["observation_type"] == "model_call"), "observation_type": "turn"}]
            batches.append((table, rows))
        return Pass(batches, done.next_cursor, done.diagnostics)

    return wrapped


def _ignore_cursor(adapter):
    return lambda evidence, cursor, project_ref: adapter(evidence, None, project_ref)


def test_suite_rejects_a_drifting_adapter():
    for name, adapter in ADAPTERS.items():
        assert projection_problems(_drop_first_call(adapter), name, "two_calls")
    transcript = ADAPTERS["claude_code_transcript"]
    assert gap_problems(_filter_observations(transcript, lambda r: r["observation_type"] != "turn"), "claude_code_transcript")
    assert gap_problems(_add_turn_row(ADAPTERS["litellm_events"]), "litellm_events")
    assert incremental_problems(_ignore_cursor(transcript), "claude_code_transcript")


def _without_transcripts(adapter):
    def wrapped(evidence, cursor, project_ref):
        done = adapter(evidence, cursor, project_ref)
        return Pass(
            [(t, [] if t == "telemetry_transcripts" else rows) for t, rows in done.batches], done.next_cursor, done.diagnostics
        )

    return wrapped


def _swap_content(adapter):
    """Other text under a valid digest: the row still hashes, but it is not what the agent said."""

    def wrapped(evidence, cursor, project_ref):
        done = adapter(evidence, cursor, project_ref)
        batches = []
        for table, rows in done.batches:
            if table == "telemetry_transcripts":
                swapped = []
                for row in rows:
                    text = "swapped " + row.get("content", "")
                    swapped.append(
                        {
                            **row,
                            "content": text,
                            "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                            "content_bytes": len(text.encode("utf-8")),
                        }
                    )
                rows = swapped
            batches.append((table, rows))
        return Pass(batches, done.next_cursor, done.diagnostics)

    return wrapped


def _withhold_everything(adapter):
    def wrapped(evidence, cursor, project_ref):
        done = adapter(evidence, cursor, project_ref)
        batches = []
        for table, rows in done.batches:
            if table == "telemetry_transcripts":
                rows = [
                    {
                        **{k: v for k, v in row.items() if k != "content"},
                        "content_omitted_reason": "withheld_by_policy",
                        "content_sha256": hashlib.sha256(b"").hexdigest(),
                        "content_bytes": 0,
                    }
                    for row in rows
                ]
            batches.append((table, rows))
        return Pass(batches, done.next_cursor, done.diagnostics)

    return wrapped


@pytest.mark.parametrize("name", list(ADAPTERS))
def test_suite_rejects_a_counts_only_adapter(name):
    adapter = ADAPTERS[name]
    for scenario in sc.SCENARIOS:
        assert projection_problems(adapter, name, scenario) == []
        for mutant in (_without_transcripts, _swap_content, _withhold_everything):
            assert projection_problems(mutant(adapter), name, scenario), (scenario, mutant.__name__)


@pytest.mark.parametrize(("name", "scenario"), CASES)
def test_withheld_policy_stores_no_content(name, scenario):
    evidence = sc.withheld(name, sc.ENCODINGS[(name, scenario)]())
    done = ADAPTERS[name](evidence, None, PROJECT_REF)
    rows = _rows(done.batches, "telemetry_transcripts")
    classes = sc.SCENARIOS[scenario]["content_classes"]
    assert {row["purpose"] for row in rows} >= classes
    assert all(
        row["content_omitted_reason"] == "withheld_by_policy" and "content" not in row and row["content_bytes"] == 0
        for row in rows
    )
