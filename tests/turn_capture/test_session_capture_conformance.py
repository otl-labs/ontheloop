"""The session_capture port's gating suite (Decision 300 cl.3, Decision 212 cl.1-2): every implemented adapter meets
every scenario of tests/fixtures/session_capture_scenarios.py or declares the fact its evidence cannot carry.
Credential-free, network-free."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from src.telemetry.append import prepare_batch
from src.turn_capture import litellm_producer as lp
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
    mapped = lp.map_run(evidence["events"], evidence["host"])
    assert isinstance(mapped, lp.Mapped)
    return Pass(mapped.batches, None, dict(mapped.diagnostics))


ADAPTERS: dict[str, Callable[[dict[str, Any], Any, str], Pass]] = {
    "claude_code_transcript": _transcript,
    "litellm_events": _litellm,
}
STATEFUL = frozenset({"claude_code_transcript"})
CASES = [(adapter, scenario) for adapter in ADAPTERS for scenario in sc.SCENARIOS]


def _rows(batches: Batches, table: str) -> list[dict[str, Any]]:
    return [row for name, rows in batches for row in rows if name == table]


def project(batches: Batches) -> dict[str, Any]:
    """Reduce write batches to the scenario fact keys: root-entity open and close counts, model_call count and token sums,
    and the set of observation types."""
    sessions = _rows(batches, "telemetry_sessions")
    roots = {row["entity_ref"] for row in sessions if not row.get("parent_session_ref")}
    kinds = Counter(row["event_kind"] for row in sessions if row["entity_ref"] in roots)
    calls = [row for row in _rows(batches, "telemetry_observations") if row["observation_type"] == "model_call"]
    return {
        "session_open": kinds["open"],
        "session_close": kinds["close"],
        "model_calls": len(calls),
        "tokens": {token: sum(row[token] for row in calls) for token in sc._TOKENS},
        "observation_types": frozenset(row["observation_type"] for row in _rows(batches, "telemetry_observations")),
    }


def expected(scenario: str, gaps: frozenset[str]) -> dict[str, Any]:
    """A scenario's facts with the adapter's declared gaps removed."""
    facts = dict(sc.SCENARIOS[scenario])
    if "session_close" in gaps:
        del facts["session_close"]
    facts["observation_types"] = facts["observation_types"] - gaps
    return facts


def run(adapter: Callable[..., Pass], name: str, scenario: str) -> Pass:
    return adapter(sc.ENCODINGS[(name, scenario)](), None, PROJECT_REF)


def projection_problems(adapter: Callable[..., Pass], name: str, scenario: str) -> list[str]:
    """Facts the adapter's rows get wrong for a scenario; empty when it meets it."""
    facts = project(run(adapter, name, scenario).batches)
    want = expected(scenario, sc.GAPS[name])
    return [f"{key}: {facts.get(key)!r} != {value!r}" for key, value in want.items() if facts.get(key) != value]


def gap_problems(adapter: Callable[..., Pass], name: str) -> list[str]:
    """Declared gaps that are filled and undeclared facts that are missing, per scenario; empty when GAPS is exact."""
    declared = sc.GAPS[name]
    problems = (
        [f"undeclared gap kinds {sorted(declared - {'turn', 'session_close'})}"]
        if declared - {"turn", "session_close"}
        else []
    )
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
        return head["header"] == whole["header"] and head["turns"] == whole["turns"][:turns] and not head.get("end")
    for path, text in prefix["files"].items():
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
    assert sc.SCENARIOS == {
        "one_call": {
            "session_open": 1,
            "session_close": 1,
            "model_calls": 1,
            "tokens": {"tokens_input": 100, "tokens_output": 20, "tokens_cache_read": 5, "tokens_cache_creation": 3},
            "observation_types": frozenset({"model_call", "turn"}),
        },
        "two_calls": {
            "session_open": 1,
            "session_close": 1,
            "model_calls": 2,
            "tokens": {"tokens_input": 150, "tokens_output": 30, "tokens_cache_read": 5, "tokens_cache_creation": 10},
            "observation_types": frozenset({"model_call", "turn"}),
        },
    }
    assert {scenario for _, scenario in sc.PREFIXES} == {"two_calls"}
    assert sc.GAPS["claude_code_transcript"] == frozenset()
    assert sc.GAPS["litellm_events"] == frozenset({"turn"})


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
