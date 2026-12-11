"""Telemetry-lexicon canonical-tables resolution check (rec-3059 first-wave enforcer build).

Asserts docs/contracts/telemetry-lexicon.yaml's lexicon.model.canonical_tables each resolve to
an existing Class A contract (docs/contracts/<table>.yaml, contract.class == "A", contract.id ==
<table>), and that every lexicon.model.collapses target names one of those canonical tables.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.checks import registry
from scripts.checks.contracts.validate_telemetry_field_realization import LexiconTablesError, canonical_tables
from scripts.contracts import ContractValidationError, load_contract, resolve_refs
from scripts.paths import contracts_dir as _contracts_dir
from scripts.telemetry_fact_index.contracts import parse_address

_CONTRACT_NAME = "telemetry-lexicon.yaml"
_TABLE_LIST_LEGS = 7
_GATHER_ERRORS = (ImportError, KeyError, ValueError, TypeError, AttributeError, OSError, yaml.YAMLError)


def column_oracle(table: str, semantics: dict[str, Any]) -> frozenset[str]:
    """The projection's caller-known columns: role "input" columns plus each key plan's ref field."""
    from src.telemetry.identity import KEY_PLANS  # noqa: PLC0415

    columns = semantics["ops_tables"][table]["columns"]
    inputs = {name for name, spec in columns.items() if (spec or {}).get("role") == "input"}
    return frozenset(inputs | {plan.ref_field for plan in KEY_PLANS[table].values()})


def _gather_copies() -> dict[str, Any]:
    """The live copies the equality legs compare; function-local from-imports keep the check's import cost and cycles away."""
    import re  # noqa: PLC0415

    from scripts.telemetry_capture.verify_due import FINGERPRINTED_TABLES  # noqa: PLC0415
    from scripts.telemetry_verify.orphans import _TABLES as ORPHAN_TABLES  # noqa: PLC0415
    from src.common.ducklake_event_read_sql import TELEMETRY_HEALTH_SQL  # noqa: PLC0415
    from src.common.ducklake_event_reads import _EVENT_TABLES  # noqa: PLC0415
    from src.common.ducklake_scd2_schema import (  # noqa: PLC0415
        load_field_semantics,
        ops_table_names,
        table_write_boundary,
    )
    from src.telemetry.identity import KEY_PLANS  # noqa: PLC0415
    from src.turn_capture.observations import OBSERVATION_COLUMNS  # noqa: PLC0415
    from src.turn_capture.record_turn import TABLES as RECORD_TURN_TABLES  # noqa: PLC0415
    from src.turn_capture.sessions import AGENT_COLUMNS, SESSION_COLUMNS  # noqa: PLC0415
    from src.turn_capture.transcripts import TRANSCRIPT_COLUMNS  # noqa: PLC0415

    semantics = load_field_semantics()
    column_tuples = {
        "telemetry_sessions": SESSION_COLUMNS,
        "telemetry_agents": AGENT_COLUMNS,
        "telemetry_observations": OBSERVATION_COLUMNS,
        "telemetry_transcripts": TRANSCRIPT_COLUMNS,
    }
    copies: dict[str, Any] = {
        "src/turn_capture/record_turn.py TABLES": set(RECORD_TURN_TABLES),
        "src/telemetry/identity.py KEY_PLANS": set(KEY_PLANS),
        "src/common/ducklake_event_read_sql.py TELEMETRY_HEALTH_SQL": set(
            re.findall(r"'(telemetry_\w+)'", TELEMETRY_HEALTH_SQL)
        ),
        "scripts/telemetry_capture/verify_due.py FINGERPRINTED_TABLES": set(FINGERPRINTED_TABLES),
        "bundled projection telemetry_append tables": {
            t for t in ops_table_names(semantics) if table_write_boundary(t, semantics) == "telemetry_append"
        },
        "src/common/ducklake_event_reads.py _EVENT_TABLES": set(_EVENT_TABLES),
        "scripts/telemetry_verify/orphans.py _TABLES": set(ORPHAN_TABLES),
    }
    copies["columns"] = {table: (tuple(cols), column_oracle(table, semantics)) for table, cols in column_tuples.items()}
    return copies


def copy_errors(canonical: tuple[str, ...] | list[str], copies: dict[str, Any] | None = None) -> list[str]:
    """One error line per drifted copy of the canonical table list or of a turn_capture column tuple (Decision 301 cl.4)."""
    if copies is None:
        try:
            copies = _gather_copies()
        except _GATHER_ERRORS as exc:
            return [f"copy legs: could not gather the live copies: {type(exc).__name__}: {exc}"]
    errors: list[str] = []
    want = set(canonical)
    for name, held in copies.items():
        if name == "columns":
            continue
        if not held:
            errors.append(f"{name}: no table names found")
            continue
        if set(held) != want:
            errors.append(f"{name}: missing {sorted(want - set(held))}, extra {sorted(set(held) - want)}")
    for table in canonical:
        pair = (copies.get("columns") or {}).get(table)
        if pair is None:
            errors.append(f"turn_capture column tuple for {table}: no tuple mapped to this canonical table")
            continue
        cols, known = pair
        if len(set(cols)) != len(cols):
            errors.append(
                f"turn_capture column tuple for {table}: duplicated columns {sorted({c for c in cols if cols.count(c) > 1})}"
            )
        if set(cols) != set(known):
            errors.append(
                f"turn_capture column tuple for {table}: missing {sorted(set(known) - set(cols))}, "
                f"extra {sorted(set(cols) - set(known))}"
            )
    return errors


def _dig(data: object, *keys: str) -> object:
    """Walk nested mappings by `keys`; returns None the moment any level is not a mapping."""
    cur = data
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _resolves_to_class_a(target_dir: Path, table: str) -> bool:
    contract_path = target_dir / f"{table}.yaml"
    if not contract_path.is_file():
        return False
    try:
        data = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return False
    contract = data.get("contract") if isinstance(data, dict) else None
    if not isinstance(contract, dict):
        return False
    return contract.get("class") == "A" and contract.get("id") == table


def _resolved_fields(target_dir: Path, table: str, cache: dict[str, object]) -> dict | None:
    if table not in cache:
        path = target_dir / f"{table}.yaml"
        try:
            cache[table] = resolve_refs(load_contract(path), target_dir) if path.is_file() else None
        except ContractValidationError:
            cache[table] = None
    return cache[table]  # type: ignore[return-value]


def _facts_errors(target_dir: Path, terms: object) -> tuple[list[str], int]:
    """Errors and the number of facts entries examined: bare resolvable addresses, one discriminator, lower-case unique aka."""
    errors: list[str] = []
    examined = 0
    cache: dict[str, object] = {}
    for term in terms if isinstance(terms, list) else []:
        name = term.get("term") if isinstance(term, dict) else None
        aka: list[Any] = term["aka"] if isinstance(term, dict) and isinstance(term.get("aka"), list) else []
        if any(not isinstance(a, str) or a != a.lower() for a in aka) or len(set(aka)) != len(aka):
            errors.append(f"term {name!r}: aka words must be lower case and unique")
        for entry in (term.get("facts") or []) if isinstance(term, dict) else []:
            examined += 1
            if not isinstance(entry, str):
                errors.append(f"term {name!r}: facts entry {entry!r} is not a bare address string (Decision 95)")
                continue
            try:
                table, column, _key, disc = parse_address(entry)
            except ValueError:
                errors.append(f"term {name!r}: facts entry {entry!r} is not a fact address")
                continue
            fields = _resolved_fields(target_dir, table, cache)
            if fields is None or column not in fields:
                errors.append(f"term {name!r}: facts entry {entry!r} names no resolved field {table}.{column}")
                continue
            if len(disc) > 1:
                errors.append(f"term {name!r}: facts entry {entry!r} carries more than one discriminator")
            for dname, value in disc.items():
                spec = fields.get(dname)
                accepted = ((getattr(spec, "dq_intent", None) or {}).get("accepted_values") or {}).get("values") or []
                if spec is None or value not in [str(v) for v in accepted]:
                    errors.append(
                        f"term {name!r}: facts entry {entry!r}: {dname}={value} is not an accepted value of {table}.{dname}"
                    )
    return errors, examined


@registry.register("validate_telemetry_lexicon_tables", owner="platform")
def validate_telemetry_lexicon_tables(failed: list[str], *, contracts_dir: Path | None = None) -> None:
    """Fail if a canonical_tables entry does not resolve to a Class A contract, or a collapses
    target does not name a canonical table."""
    print("\n=== Telemetry-lexicon canonical-tables resolution ===")
    target_dir = contracts_dir if contracts_dir is not None else _contracts_dir()
    path = target_dir / _CONTRACT_NAME

    if not path.is_file():
        failed.append(f"Telemetry-lexicon canonical-tables: {path} not found")
        registry.skipped(f"{_CONTRACT_NAME} not found")
        return
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        failed.append(f"Telemetry-lexicon canonical-tables: could not read/parse {path}: {exc}")
        registry.skipped(f"{_CONTRACT_NAME} not parseable")
        return

    try:
        canonical = list(canonical_tables(target_dir))
    except LexiconTablesError as exc:
        failed.append(f"Telemetry-lexicon canonical-tables: {exc}")
        registry.skipped(f"{_CONTRACT_NAME} missing or empty 'lexicon.model.canonical_tables'")
        return

    facts_errors, facts_examined = _facts_errors(target_dir, _dig(data, "lexicon", "terms"))
    legs = copy_errors(canonical) if contracts_dir is None else []
    leg_count = 0 if contracts_dir is not None else _TABLE_LIST_LEGS + len(canonical)
    registry.examined(len(canonical) + facts_examined + leg_count, unit="canonical_tables, facts entries and copy legs")
    failed.extend(f"Telemetry-lexicon facts: {err}" for err in facts_errors)
    failed.extend(f"Telemetry-lexicon copies: {err}" for err in legs)
    canonical_set = set(canonical)
    unresolved = sorted(t for t in canonical if not _resolves_to_class_a(target_dir, t))
    if unresolved:
        failed.append(
            f"Telemetry-lexicon canonical-tables: {_CONTRACT_NAME} canonical_tables entr(y/ies) do not "
            f"resolve to an existing Class A contract: {unresolved}"
        )

    collapses = _dig(data, "lexicon", "model", "collapses")
    bad_collapses: list[tuple[str, str]] = []
    if isinstance(collapses, dict):
        for source, target_desc in collapses.items():
            target_table = str(target_desc).split(" ", 1)[0]
            if target_table not in canonical_set:
                bad_collapses.append((source, target_table))
    if bad_collapses:
        failed.append(
            f"Telemetry-lexicon canonical-tables: {_CONTRACT_NAME} collapses target(s) do not name a "
            f"canonical table: {bad_collapses}"
        )

    if not unresolved and not bad_collapses and not facts_errors and not legs:
        print(
            f"  PASS: {_CONTRACT_NAME} -- {len(canonical)} canonical_tables resolve to Class A contracts, "
            f"all collapses targets are canonical" + (f"; {leg_count} copy legs hold equal." if leg_count else ".")
        )
