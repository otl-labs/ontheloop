"""Mirror test for validate_telemetry_field_realization: a synthetic world passes, then one planted defect per rule fails
closed naming table and field, plus the live repository, in-memory mutations of it, and registry accounting.

ontheloop/telemetry/field_owners.yaml is one of its inputs; naming it here makes the fast tier run this module when only that
file changes."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.contracts import validate_telemetry_field_realization as check
from scripts.checks.contracts._manifest import ENTRIES
from scripts.checks.contracts.validate_telemetry_field_realization import LexiconTablesError, canonical_tables
from scripts.paths import role_rel

ROOT = Path(__file__).resolve().parents[3]
TABLES = canonical_tables()
T = "telemetry_sessions"
_ROADMAP = (
    "  - id: T1.1\n    exit_criteria:\n      - id: c1\n        text: g is not written yet\n        status: open\n"
    "      - id: c2\n        text: y\n        status: met\n"
    "  - id: T2.2\n    exit_criteria:\n      - id: c1\n        status: open\n"
)


def _table() -> dict[str, Any]:
    return {
        "fields": {
            "event_id": {"$ref": "envelope#/event_id"},
            "a": {"populated_by": "the claude_code producer, at the open event."},
            "d": {"populated_by": "the claude_code and second producers, at the open event."},
            "h": {"populated_by": "the claude_code producer."},
            "u": {"populated_by": "unproduced (no producer writes it)"},
            "g": {"populated_by": "unproduced (no producer writes it)"},
            "r": {"derivation": {"timing": "read"}, "populated_by": "a named reader verb"},
        },
        "realization": {
            "produced": {"write_boundary": ["event_id"], "claude_code": ["a", "d", "h"], "second": ["d"]},
            "unproduced": {"rec-9": ["u"], "T1.1:c1": ["g"]},
        },
    }


def _world() -> dict[str, Any]:
    row = {"event_id": "E", "a": 1, "d": 2, "table": T}
    return {
        "contracts": {t: _table() for t in TABLES},
        "producers": ["claude_code", "second"],
        "golden": {
            "claude_code": {"normalised_out": ["h"], "rows": {t: [dict(row, table=t)] for t in TABLES}},
            "second": {"normalised_out": [], "rows": {t: [{"event_id": "E", "d": 2}] for t in TABLES}},
        },
        "field_semantics": {
            "ops_tables": {t: {"columns": {"event_id": {"role": "derived"}, "a": {"role": "input"}}} for t in TABLES}
        },
        "roadmap_text": _ROADMAP,
    }


def _block(w: dict[str, Any]) -> dict[str, Any]:
    return w["contracts"][T]["realization"]


def _field(w: dict[str, Any], name: str) -> dict[str, Any]:
    return w["contracts"][T]["fields"][name]


def _drop_field(w: dict[str, Any]) -> None:
    _block(w)["produced"]["claude_code"].remove("a")


def _dup_field(w: dict[str, Any]) -> None:
    _block(w)["produced"]["claude_code"].append("a")


def _both(w: dict[str, Any]) -> None:
    _block(w)["unproduced"]["rec-9"].append("a")


def _wb_and_producer(w: dict[str, Any]) -> None:
    _block(w)["produced"]["claude_code"].append("event_id")


def _with_retired(w: dict[str, Any]) -> None:
    for table in w["contracts"].values():
        table["fields"]["x"] = {"populated_by": "retired (never written; dropped at the table's next column change)"}
        table["realization"]["retired"] = {"rec-9": ["x"]}


def _retired_and_produced(w: dict[str, Any]) -> None:
    _with_retired(w)
    _block(w)["produced"]["claude_code"].append("x")


def _retired_and_unproduced(w: dict[str, Any]) -> None:
    _with_retired(w)
    _block(w)["unproduced"]["rec-9"].append("x")


def _retired_unknown(w: dict[str, Any]) -> None:
    _with_retired(w)
    _block(w)["retired"]["rec-9"].append("nope")


def _retired_emitted(w: dict[str, Any]) -> None:
    _with_retired(w)
    w["golden"]["claude_code"]["rows"][T][0]["x"] = 1


def _held_label(w: dict[str, Any]) -> None:
    _block(w)["unproduced"]["held:feedback-loop-gate"] = ["u"]
    _block(w)["unproduced"]["rec-9"].remove("u")


def _retired_owner_not_rec(w: dict[str, Any]) -> None:
    _with_retired(w)
    _block(w)["retired"] = {"T1.1:c1": ["x"]}


def _criterion_not_named(w: dict[str, Any]) -> None:
    w["roadmap_text"] = w["roadmap_text"].replace("g is not written yet", "something else")


def _retired_prefix(w: dict[str, Any]) -> None:
    _with_retired(w)
    _field(w, "x")["populated_by"] = "retired-later (never written)"


def _retired_names_owner(w: dict[str, Any]) -> None:
    _with_retired(w)
    _field(w, "x")["populated_by"] = "retired (never written; rec-9 drops it)"


def _gap(w: dict[str, Any]) -> None:
    _block(w)["owner_gaps"] = ["planted gap"]


def _two_owners(w: dict[str, Any]) -> None:
    _block(w)["unproduced"]["T1.1:c1"].append("u")


def _unknown(w: dict[str, Any]) -> None:
    _block(w)["produced"]["claude_code"].append("nope")


def _read_derived(w: dict[str, Any]) -> None:
    _block(w)["produced"]["claude_code"].append("r")


def _no_block(w: dict[str, Any]) -> None:
    del w["contracts"][T]["realization"]


def _unregistered(w: dict[str, Any]) -> None:
    _block(w)["produced"]["ghost"] = ["a"]


def _wb_missing(w: dict[str, Any]) -> None:
    w["field_semantics"]["ops_tables"][T]["columns"]["tenant_id"] = {"role": "derived"}


def _wb_extra(w: dict[str, Any]) -> None:
    w["field_semantics"]["ops_tables"][T]["columns"]["event_id"]["role"] = "input"


def _absent_from_corpus(w: dict[str, Any]) -> None:
    w["golden"]["claude_code"]["rows"][T] = [{"event_id": "E", "d": 2, "table": T}]


def _no_golden(w: dict[str, Any]) -> None:
    del w["golden"]["claude_code"]


def _stale_unproduced(w: dict[str, Any]) -> None:
    w["golden"]["claude_code"]["rows"][T][0]["u"] = 5


def _uncredited(w: dict[str, Any]) -> None:
    _block(w)["produced"]["claude_code"].remove("a")
    _block(w)["unproduced"]["rec-9"].append("a")
    w["golden"]["claude_code"]["rows"][T][0].pop("u", None)
    _field(w, "a")["populated_by"] = "unproduced (no producer writes it)"


def _uncredited_column(w: dict[str, Any]) -> None:
    w["contracts"][T]["fields"]["z"] = {"populated_by": "the claude_code producer."}
    _block(w)["produced"]["claude_code"].append("z")
    w["golden"]["claude_code"]["rows"][T][0]["z"] = 1
    _block(w)["produced"]["claude_code"].remove("z")
    _block(w)["produced"]["second"].append("z")


def _bad_owner(w: dict[str, Any]) -> None:
    _block(w)["unproduced"]["soon"] = []
    _block(w)["unproduced"]["soon"].append("u")
    _block(w)["unproduced"]["rec-9"].remove("u")


def _missing_criterion(w: dict[str, Any]) -> None:
    _block(w)["unproduced"]["T9.9:c1"] = ["u"]
    _block(w)["unproduced"]["rec-9"].remove("u")


def _met_criterion(w: dict[str, Any]) -> None:
    _block(w)["unproduced"]["T1.1:c2"] = ["u"]
    _block(w)["unproduced"]["rec-9"].remove("u")


def _unproduced_names_producer(w: dict[str, Any]) -> None:
    _field(w, "u")["populated_by"] = "the claude_code producer."


def _produced_says_unproduced(w: dict[str, Any]) -> None:
    _field(w, "a")["populated_by"] = "unproduced (no producer writes it)"


def _producer_says_boundary(w: dict[str, Any]) -> None:
    _field(w, "a")["populated_by"] = "the write boundary at the open event."


def _names_rec_owner(w: dict[str, Any]) -> None:
    _field(w, "u")["populated_by"] = "unproduced (rec-10 will write it)"


def _names_criterion_owner(w: dict[str, Any]) -> None:
    _field(w, "g")["populated_by"] = "unproduced (T1.1:c1 will write it)"


def _wrong_placement(w: dict[str, Any]) -> None:
    _field(w, "u")["populated_by"] = "retired (no producer writes it)"


def _one_of_two(w: dict[str, Any]) -> None:
    _field(w, "d")["populated_by"] = "the claude_code producer."


DEFECTS: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("R1-missing", _drop_field, f"{T}.a: stored field is in neither"),
    ("R1-duplicate", _dup_field, "lists a field more than once"),
    ("R1-both", _both, f"{T}.a: stored field is both produced and unproduced"),
    ("R1-wb-and-producer", _wb_and_producer, f"{T}.event_id: write_boundary is credited together"),
    ("R1-two-owners", _two_owners, f"{T}.u: stored field has more than one unproduced owner"),
    ("R1-unknown", _unknown, f"{T}.nope: listed in realization but is not a contract field"),
    ("R1-read-derived", _read_derived, f"{T}.r: read-derived field listed"),
    ("R1-no-block", _no_block, f"{T}: no realization block"),
    ("R1-retired-and-produced", _retired_and_produced, f"{T}.x: stored field is both retired and produced"),
    ("R1-retired-and-unproduced", _retired_and_unproduced, f"{T}.x: stored field is both retired and unproduced"),
    ("R1-retired-unknown", _retired_unknown, f"{T}.nope: listed in realization but is not a contract field"),
    ("R2-unregistered", _unregistered, "produced key 'ghost'"),
    ("R3-missing", _wb_missing, "missing ['tenant_id']"),
    ("R3-extra", _wb_extra, "extra ['event_id']"),
    ("R4-absent", _absent_from_corpus, f"{T}.a: credited to claude_code but never non-null"),
    ("R4-no-golden", _no_golden, "registers no golden_index"),
    ("R5-stale", _stale_unproduced, f"{T}.u: marked unproduced but claude_code's golden rows emit it"),
    ("R5-retired-emitted", _retired_emitted, f"{T}.x: marked retired but claude_code's golden rows emit it"),
    ("R6-uncredited", _uncredited_column, f"{T}.z: claude_code's golden rows emit it but the block does not credit it"),
    ("R7-malformed", _bad_owner, "owner 'soon' is malformed"),
    ("R7-missing-criterion", _missing_criterion, "owner T9.9:c1 is not an open roadmap criterion"),
    ("R7-held-label", _held_label, "owner 'held:feedback-loop-gate' is malformed"),
    ("R7-retired-owner-not-rec", _retired_owner_not_rec, "retired owner 'T1.1:c1' is malformed"),
    ("R7-criterion-not-named", _criterion_not_named, f"{T}.g: owner T1.1:c1's criterion text does not name the field"),
    ("R7-met-criterion", _met_criterion, "criterion met: move these columns to produced"),
    ("R8-unproduced-names-producer", _unproduced_names_producer, f"{T}.u: populated_by must start with 'unproduced'"),
    (
        "R8-produced-says-unproduced",
        _produced_says_unproduced,
        f"{T}.a: populated_by must start with 'the claude_code producer'",
    ),
    ("R8-producer-says-boundary", _producer_says_boundary, f"{T}.a: populated_by must start with 'the claude_code producer'"),
    ("R7-gap", _gap, "planted gap"),
    ("R8-retired-prefix", _retired_prefix, f"{T}.x: populated_by must start with 'retired'"),
    ("R8-retired-names-owner", _retired_names_owner, f"{T}.x: populated_by names an owner"),
    ("R8-names-rec-owner", _names_rec_owner, f"{T}.u: populated_by names an owner"),
    ("R8-names-criterion-owner", _names_criterion_owner, f"{T}.g: populated_by names an owner"),
    ("R8-wrong-placement", _wrong_placement, f"{T}.u: populated_by must start with 'unproduced'"),
    ("R8-one-of-two", _one_of_two, "must start with 'the claude_code and second producers'"),
]


def test_clean_synthetic_world_passes() -> None:
    errors, examined = check.realization_errors(_world())
    assert errors == []
    assert examined == 6 * len(TABLES)


@pytest.mark.parametrize(("name", "mutate", "expected"), DEFECTS, ids=[d[0] for d in DEFECTS])
def test_each_rule_fails_closed(name: str, mutate: Callable[[dict[str, Any]], None], expected: str) -> None:
    world = copy.deepcopy(_world())
    mutate(world)
    errors, _ = check.realization_errors(world)
    assert any(expected in e for e in errors), (name, errors)


def test_clean_world_with_retired_passes() -> None:
    world = _world()
    _with_retired(world)
    errors, examined = check.realization_errors(world)
    assert errors == []
    assert examined == 7 * len(TABLES)


def test_retired_owner_boundary_in_populated_by() -> None:
    world = _world()
    _with_retired(world)
    _field(world, "x")["populated_by"] = "retired"
    assert check.realization_errors(world)[0] == []
    _field(world, "x")["populated_by"] = "retired: never written"
    assert any("must start with 'retired'" in e for e in check.realization_errors(world)[0])


def _contracts() -> dict[str, Any]:
    world = _world()
    _with_retired(world)
    return world["contracts"]


def _row(rec: str, **kw: Any) -> dict[str, Any]:
    return {"id": rec, "status": "open", "title": "u g x", "context": "", "acceptance": "", **kw}


def test_owner_recs_lists_unproduced_and_retired_rec_owners() -> None:
    assert check.owner_recs(_contracts()) == ["rec-9"]
    contracts = _contracts()
    contracts[T]["realization"]["unproduced"]["rec-10"] = ["z"]
    assert check.owner_recs(contracts) == ["rec-9", "rec-10"]


def test_closed_rec_owner_is_reported() -> None:
    errors = check.owner_errors(_contracts(), [_row("rec-9", status="closed")], [])
    assert any(f"{T}.x: owner rec-9 is closed" in e for e in errors)
    assert check.owner_errors(_contracts(), [_row("rec-9")], []) == []


def test_rec_owner_must_name_each_field() -> None:
    errors = check.owner_errors(_contracts(), [_row("rec-9", title="u inference-x")], [])
    assert any(f"{T}.x: owner rec-9 does not name the field" in e for e in errors)
    contracts = _contracts()
    contracts[T]["realization"]["retired"]["rec-9"] = ["provider"]
    errors = check.owner_errors(contracts, [_row("rec-9", title="u x inference-provider")], [])
    assert any(f"{T}.provider: owner rec-9 does not name" in e for e in errors)


def test_missing_owner_rec_is_reported() -> None:
    assert any("was not found" in e for e in check.owner_errors(_contracts(), [], ["rec-9"]))
    assert any("has no status" in e for e in check.owner_errors(_contracts(), [_row("rec-9", status=None)], []))


def test_folded_criterion_text_names_its_field() -> None:
    folded = (
        "  - id: T1.1\n    exit_criteria:\n      - id: c1\n        text: >-\n          first line\n"
        "          names g here\n        status: open\n"
    )
    assert check.criterion_text(folded, "T1.1:c1") == "first line names g here"
    world = _world()
    world["roadmap_text"] = folded
    assert check.realization_errors(world)[0] == []
    assert check.criterion_text(folded, "T9.9:c1") is None


_RETIRED_14 = {
    "telemetry_sessions": (
        "rec-4599",
        ["steps_total", "failure_phase", "coverage_before", "coverage_after", "plan_slug", "scope_drift_files"],
    ),
    "telemetry_observations": ("rec-4600", ["acceptance_passed", "time_lost_seconds", "rec_id"]),
    "telemetry_agents": ("rec-4711", ["provider", "findings_count", "lambda_request_id"]),
    "telemetry_transcripts": ("rec-4601", ["token_count", "rec_id"]),
}


def test_live_retired_columns_are_stubs() -> None:
    inputs = _live()
    for table, (rec, names) in _RETIRED_14.items():
        contract = inputs["contracts"][table]
        block = contract["realization"]
        for name in names:
            assert name in (block.get("retired") or {}).get(rec, []), (table, name)
            populated = " ".join(contract["fields"][name]["populated_by"].split())
            assert populated.startswith("retired (") and "rec-" not in populated, (table, name)
            assert all(name not in v for v in (block.get("produced") or {}).values()), (table, name)
            assert all(name not in v for v in (block.get("unproduced") or {}).values()), (table, name)
            for corpus in inputs["golden"].values():
                assert all(row.get(name) is None for row in corpus["rows"].get(table, [])), (table, name)


def test_criterion_text_unparseable_block_reads_as_none() -> None:
    broken = "  - id: T1.1\n    exit_criteria:\n      - id: c1\n        text: [unclosed\n        status: open\n"
    assert check.criterion_text(broken, "T1.1:c1") is None
    assert check.criterion_text(_ROADMAP, "rec-9") is None


def test_retired_duplicates_and_two_retired_owners_are_refused() -> None:
    world = _world()
    _with_retired(world)
    _block(world)["retired"]["rec-9"].append("x")
    assert any("retired.rec-9 lists a field more than once" in e for e in check.realization_errors(world)[0])
    world = _world()
    _with_retired(world)
    _block(world)["retired"]["rec-10"] = ["x"]
    assert any("more than one retired owner" in e for e in check.realization_errors(world)[0])


def test_normalised_out_column_passes_r4_by_membership() -> None:
    errors, _ = check.realization_errors(_world())
    assert not any(".h:" in e for e in errors)


def test_criterion_status_lookup() -> None:
    assert check.criterion_status(_ROADMAP, "T1.1:c1") == "open"
    assert check.criterion_status(_ROADMAP, "T1.1:c2") == "met"
    assert check.criterion_status(_ROADMAP, "T1.1:c3") is None
    assert check.criterion_status(_ROADMAP, "T9.9:c1") is None
    assert check.criterion_status(_ROADMAP, "rec-9") is None


def _live() -> dict[str, Any]:
    return check.load_inputs(ROOT)


def test_live_repository_passes() -> None:
    errors, examined = check.realization_errors(_live())
    assert errors == []
    counted = 0
    for table in TABLES:
        spec = check.load_contracts(ROOT)[table]
        counted += sum(1 for f in spec["fields"].values() if ((f or {}).get("derivation") or {}).get("timing") != "read")
    assert examined == counted


def test_registered_wrapper_accounts_for_every_stored_field() -> None:
    failed: list[str] = []
    check.validate_telemetry_field_realization(failed, root=ROOT)
    assert failed == []
    errors, examined = check.realization_errors(_live())
    assert examined > 0 and errors == []
    assert any(e.name == "validate_telemetry_field_realization" for e in ENTRIES)
    assert registry.resolve("validate_telemetry_field_realization") is check.validate_telemetry_field_realization


def test_live_contract_mutations_are_caught() -> None:
    base = _live()
    removed = copy.deepcopy(base)
    removed["contracts"]["telemetry_sessions"]["realization"]["produced"]["claude_code"].remove("branch")
    errors, _ = check.realization_errors(removed)
    assert any("telemetry_sessions.branch" in e and "(R1)" in e for e in errors)
    moved = copy.deepcopy(base)
    block = moved["contracts"]["telemetry_sessions"]["realization"]
    block["produced"]["claude_code"].remove("harness_session_key")
    block.setdefault("unproduced", {}).setdefault("rec-4599", []).append("harness_session_key")
    errors, _ = check.realization_errors(moved)
    assert any("telemetry_sessions.harness_session_key" in e and "(R5)" in e for e in errors)


def _copy_inputs(dest: Path) -> None:
    import shutil

    for rel in (
        role_rel("parser_versions"),
        role_rel("field_semantics"),
        role_rel("telemetry_field_owners"),
        "docs/ROADMAP-PLATFORM.yaml",
    ):
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dest / rel)
    shutil.copytree(ROOT / "tests/fixtures/turn_capture/golden", dest / "tests/fixtures/turn_capture/golden")
    # Every contract: which targets the table contracts $ref, and who else $refs them (R8's one-contract rule).
    shutil.copytree(ROOT / "docs/contracts", dest / "docs/contracts")


def test_producer_without_golden_index_loads_without_a_corpus(tmp_path: Path) -> None:
    _copy_inputs(tmp_path)
    path = tmp_path / role_rel("parser_versions")
    versions = yaml.safe_load(path.read_text(encoding="utf-8"))
    versions["producers"]["bare"] = {"current": 1, "history": []}
    path.write_text(yaml.safe_dump(versions), encoding="utf-8")
    loaded = check.load_inputs(tmp_path)
    assert "bare" in loaded["producers"] and "bare" not in loaded["golden"]


def test_wrapper_reports_unreadable_inputs(tmp_path: Path) -> None:
    failed: list[str] = []
    check.validate_telemetry_field_realization(failed, root=tmp_path)
    assert len(failed) == 1 and "inputs unreadable" in failed[0]


def test_wrapper_reports_rule_failures(tmp_path: Path) -> None:
    _copy_inputs(tmp_path)
    path = tmp_path / "docs/contracts/telemetry_agents.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("\nrealization:\n", "\nrealization_off:\n"), encoding="utf-8")
    failed: list[str] = []
    check.validate_telemetry_field_realization(failed, root=tmp_path)
    assert any("telemetry_agents" in f for f in failed)


def test_duplicate_unproduced_field_is_refused() -> None:
    world = _world()
    _block(world)["unproduced"]["rec-9"].append("u")
    errors, _ = check.realization_errors(world)
    assert any("unproduced.rec-9 lists a field more than once" in e for e in errors)


def test_wrapper_reports_a_malformed_block_instead_of_crashing(tmp_path: Path) -> None:
    _copy_inputs(tmp_path)
    path = tmp_path / "docs/contracts/telemetry_agents.yaml"
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec["realization"] = ["not", "a", "mapping"]
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    failed: list[str] = []
    check.validate_telemetry_field_realization(failed, root=tmp_path)
    assert len(failed) == 1 and "inputs unreadable" in failed[0]


def test_canonical_tables_reader(tmp_path: Path) -> None:
    def write(body: Any) -> None:
        doc = {"lexicon": {"model": {"canonical_tables": body}}}
        (tmp_path / "telemetry-lexicon.yaml").write_text(yaml.dump(doc), encoding="utf-8")

    write(["b_table", "a_table"])
    assert canonical_tables(tmp_path) == ("b_table", "a_table")
    for body in ([], ["x", 3], ["x", "x"], "scalar"):
        write(body)
        with pytest.raises(LexiconTablesError):
            canonical_tables(tmp_path)
    (tmp_path / "telemetry-lexicon.yaml").write_text("lexicon: [unclosed", encoding="utf-8")
    with pytest.raises(LexiconTablesError):
        canonical_tables(tmp_path)
    (tmp_path / "telemetry-lexicon.yaml").unlink()
    with pytest.raises(LexiconTablesError):
        canonical_tables(tmp_path)


def test_ref_field_derivation_is_read_from_its_target(tmp_path: Path) -> None:
    _copy_inputs(tmp_path)
    raw = yaml.safe_load((tmp_path / "docs/contracts/telemetry_observations.yaml").read_text(encoding="utf-8"))
    assert set(raw["fields"]["cost_usd"]) == {"$ref"}
    inputs = check.load_inputs(tmp_path)
    errors, _ = check.realization_errors(inputs)
    assert errors == []
    assert "cost_usd" not in check.stored_fields(inputs["contracts"]["telemetry_observations"])


def test_r8_covers_a_single_table_ref_target() -> None:
    world = _world()
    _field(world, "a")["populated_by"] = "somebody else"
    world["refs"] = {T: {"a": "solo.yaml"}}
    errors, _ = check.realization_errors(world)
    assert any(f"{T}.a: populated_by must start with" in e for e in errors)
    world["refs"]["ops_recommendations"] = {"other": "solo.yaml"}
    errors, _ = check.realization_errors(world)
    assert errors == []


_R8_REF_FIELDS = (
    "tokens_input tokens_output tokens_cache_read tokens_cache_creation cost_usd_reported provider billing_shape "
    "reasoning_visibility reasoning_tokens usage_final usage_source requested_model reasoning_effort "
    "cache_creation_1h_tokens cache_creation_5m_tokens parent_observation_id"
)


def test_r8_live_scope_is_the_one_contract_targets() -> None:
    inputs = _live()
    for table in TABLES:
        for name in inputs["refs"].get(table, {}):
            inputs["contracts"][table]["fields"][name]["populated_by"] = "nobody"
    errors, _ = check.realization_errors(inputs)
    checked = {e.split(":")[0] for e in errors if e.endswith("(R8)")}
    assert checked == {f"telemetry_observations.{name}" for name in _R8_REF_FIELDS.split()}


def test_wrapper_reports_a_dangling_ref_instead_of_crashing(tmp_path: Path) -> None:
    _copy_inputs(tmp_path)
    (tmp_path / "docs/contracts/telemetry-model-usage.yaml").unlink()
    failed: list[str] = []
    check.validate_telemetry_field_realization(failed, root=tmp_path)
    assert len(failed) == 1 and "inputs unreadable" in failed[0]
