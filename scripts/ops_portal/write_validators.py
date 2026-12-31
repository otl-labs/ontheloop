"""The portal's derived row-rule pre-check (rec-4158, Decision 210 cl.3).

Owner-concern: gate_write runs the DuckLake writer's own pure gate (schema_gate and check_write) over the repo's
field_semantics.yaml projection of the Class A contract, so file_rec, update_rec, file_decision and update_decision
refuse early with the rule the writer would apply. It is a derived pre-check, never authoritative: the writer
re-evaluates every rule (Decision 81 cl.5 as widened by Decision 210 cl.5). The producer-side rules no row-local
evaluator can run (acceptance lint and the glossary rule, whose ground is house style the repository's profile decides)
are driven from the contract's own exemptions; dependency existence is enforced by the writer (reference_columns) and
this module's lookup is its derived pre-check. A leg the contract declares advisory is run and reported (a LintResult,
one stderr line), never refused; every other producer leg refuses as before. This path is named by the
ops_recommendations contract as the acceptance_lint and glossary_lint exemption owner; it must not move.
"""

from __future__ import annotations

import copy
import dataclasses
import functools
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, cast

import yaml

from scripts.ops_portal.acceptance_lint import lint_acceptance_command
from scripts.ops_portal.writer_transport import _project_ops_record
from scripts.paths import contract, current, role
from src.common.ducklake_scd2_schema import SchemaGateError, resolve_table_spec, schema_gate
from src.common.ducklake_write_rules import (
    WRITER_REFERENCE_KINDS,
    RowRuleViolationError,
    check_write,
    reference_columns,
)
from src.row_rules.rules import RowRules

_PLACEHOLDER_ULID = "0" * 26


def _glossary_path() -> Path:
    return contract("glossary.yaml")


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


class LintUnavailable(ValueError):
    """An advisory lint could not run (its glossary is unreadable); reported as an error result, never a refusal."""


@dataclass(frozen=True)
class LintResult:
    """One producer-side leg's outcome: pass, finding (the lint found something), error (it could not run) or skipped."""

    column: str
    kind: str
    outcome: str
    message: str = ""


class RowRuleRejected(ValueError):
    """A contract-declared row rule refused the record; names table, column, rule and limit, never the value."""

    def __init__(self, table: str, column: str, rule: str, limit: str, exclude_before: str | None) -> None:
        self.table = table
        self.column = column
        self.rule = rule
        self.exclude_before = exclude_before
        since = f"; exclude_before {exclude_before}" if exclude_before else ""
        super().__init__(f"{table}.{column}: {limit} (row rule {rule}{since})")


def _limit_in_words(rule: str, spec: dict[str, Any]) -> str:
    if rule == "min_length":
        return f"must be at least {spec.get('min_length')} stripped characters"
    if rule == "accepted_values":
        return f"must be one of {list(spec.get('accepted_values', []))!r}"
    if rule == "pattern":
        return f"must match {spec.get('pattern')!r}"
    if rule == "array_element_format":
        return f"elements must match {spec.get('array_element_format')!r}"
    if rule == "not_null":
        return "is required"
    if rule == "json_object":
        return (
            f"must be a JSON object of a declared schema_version within {spec.get('json_object', {}).get('max_bytes')} bytes"
        )
    return "violates its declared rule"


_rec_exists_memo: dict[str, bool] = {}


def _rec_exists(rec_id: str, reader: object | None = None) -> bool:
    """True iff rec_id resolves against the full corpus via rec_by_id (open, closed, or
    superseded alike -- existence, not open-set membership; PLAN-dependency-referential-integrity).

    Memoises POSITIVE results only: ids are writer-allocated, so an id absent at T and filed
    at T+1 must not stay cached absent and reject a legitimate later dependency in the same
    process. `_rec_exists_memo` is module-level and directly clearable by tests.

    Reuses its own make_reader/rec_by_id shape (mirrors ops_data_portal._fetch_rec_from_reader's
    shape) rather than importing that facade function: scripts.ops_portal is not allowed to
    import scripts.ops_data_portal (.importlinter no-cycles-ops-data-portal-executor), so reusing
    the facade helper here would be an out-of-scope-boundary edit to add a new ignore_imports
    carve-out. `reader`, when supplied, is used as-is (Decision 88 invariant (i): the caller holds
    ONE reader across a whole write's element list rather than one per element) -- a fresh reader
    is constructed only when the caller has none to share. Loud-fails on an unreachable reader
    (Decision 84 I-3/I-4) -- no error handling here, propagates as-is.
    """
    if _rec_exists_memo.get(rec_id):
        return True
    if reader is None:
        from src.common.ducklake_reader_client import DuckLakeReader, make_reader  # noqa: PLC0415

        reader = cast(DuckLakeReader, make_reader())
    found = bool(reader.named("rec_by_id", id=rec_id))  # type: ignore[attr-defined]
    if found:
        _rec_exists_memo[rec_id] = True
    return found


@functools.lru_cache(maxsize=None)
def _producer_params(table: str, project_root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """(column, kind) -> the declared leg's params, from the contract the projection ships from.

    A rule may take values from the active project's rows, so each project is its own entry. Rules that can't be read
    refuse the write: with no params a declared rule would run in another form than its contract states."""
    from scripts.contract_rules import declared_rules  # noqa: PLC0415

    return {(r.column, r.kind): dict(r.params) for r in declared_rules(table)}


def _acceptance_lint(column: str, value: object, params: dict[str, Any]) -> None:
    ok, msg = lint_acceptance_command(
        str(value) if value else "", require_discrimination=bool(params.get("require_discrimination", False))
    )
    if not ok:
        raise ValueError(msg)


class _AcceptanceClosable:
    """acceptance_closable for one write: the merge closer must be able to read a verdict from the command (rec-6322)."""

    def __init__(self, source: str, source_changes: bool = False) -> None:
        self._source, self._source_changes = source, source_changes

    def __call__(self, column: str, value: object, params: dict[str, Any]) -> None:
        ok, msg = lint_acceptance_command(str(value) if value else "", closable_for_source=self._source)
        if not ok:
            hint = " This update changes source, so send a closable acceptance with it." if self._source_changes else ""
            raise ValueError(f"{msg}{hint}")


class _ElementReference:
    """array_element_reference for one write: one reader across the element list, built lazily (Decision 88 (i))."""

    def __init__(self) -> None:
        self._reader: object | None = None

    def __call__(self, column: str, value: object, params: dict[str, Any]) -> None:
        if value is None:
            return
        if not isinstance(value, list):
            raise ValueError(f"{column} must be a list of strings, got {type(value).__name__}")
        elements = [str(x) for x in value]
        if self._reader is None and any(not _rec_exists_memo.get(e) for e in elements):
            from src.common.ducklake_reader_client import DuckLakeReader, make_reader  # noqa: PLC0415

            self._reader = cast(DuckLakeReader, make_reader())
        absent = [e for e in elements if not _rec_exists(e, reader=self._reader)]
        if absent:
            raise ValueError(f"{column} elements must reference existing recs; absent: {absent!r}")


@functools.lru_cache(maxsize=None)
def _load_glossary(path: Path) -> dict[str, Any]:
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise LintUnavailable(f"glossary_lint: {path.name} is not loadable ({type(exc).__name__})") from exc
    if not isinstance(loaded, dict):
        raise LintUnavailable(f"glossary_lint: {path.name} is not a mapping")
    return cast(dict[str, Any], loaded)


class _GlossaryLint:
    """glossary_lint for one write: report a sentence the stored value does not already hold that uses either relative word."""

    def __init__(self, existing: dict[str, Any] | None) -> None:
        self._existing = existing

    def __call__(self, column: str, value: object, params: dict[str, Any]) -> None:
        if value is None:
            return
        from scripts.checks.contracts import _glossary_words  # noqa: PLC0415

        contract = _load_glossary(_glossary_path())
        known = _glossary_words.identifiers(_load_glossary(role("glossary_read_as")))
        held = {s.strip() for s in _SENTENCE_END.split(str((self._existing or {}).get(column) or ""))}
        for sentence in _SENTENCE_END.split(str(value)):
            if sentence.strip() in held:
                continue
            for _, word in _glossary_words.unqualified_uses(sentence, yaml_keys=False, identifiers=known):
                derived = " (a short context is built from context_v2_json or dispute evidence)" if column == "context" else ""
                try:
                    say = _glossary_words.say_instead(word, contract)
                except (KeyError, TypeError) as exc:
                    raise LintUnavailable(f"glossary_lint: glossary.yaml has no say_instead for {word!r}") from exc
                raise ValueError(
                    f'{column}: unqualified "{word}" -- say instead: {say}, '
                    f"or quote it if it is not the relative word; see docs/contracts/glossary.yaml{derived}"
                )


# A producer leg whose verdict also depends on another column is re-run when that column changes.
_ALSO_READS = {"acceptance_closable": "source"}


def _producer_handlers(
    existing: dict[str, Any] | None, source: str = ""
) -> dict[str, Callable[[str, object, dict[str, Any]], None]]:
    return {
        "acceptance_closable": _AcceptanceClosable(source, bool(existing and source != str(existing.get("source") or ""))),
        "acceptance_lint": _acceptance_lint,
        "array_element_reference": _ElementReference(),
        "glossary_lint": _GlossaryLint(existing),
    }


def _undated_projection(fields: dict[str, Any]) -> dict[str, Any]:
    """The projection with every dated leg (and its exclude_before entry) removed, so only undated rules remain."""
    out = copy.deepcopy(fields)
    for spec in out.values():
        for kind in list(spec.get("exclude_before", {})):
            spec.pop(kind, None)
        spec.pop("exclude_before", None)
    for name, spec in out.items():
        for kind in ("not_before", "at_most"):
            other = spec.get(kind)
            if other is not None and "derived" in (spec.get("role"), out.get(other, {}).get("role")):
                spec.pop(kind)
    return out


def _run_row_rules(table: str, record: dict[str, Any], *, insert: bool) -> None:
    spec = resolve_table_spec(table)
    columns = spec.fields if insert else _undated_projection(spec.fields)
    rules = RowRules.from_projection(columns)
    now = datetime.now(timezone.utc)
    try:
        check_write(dataclasses.replace(spec, fields=columns), rules, record, now, now, _PLACEHOLDER_ULID, None)
    except RowRuleViolationError as exc:
        raise RowRuleRejected(
            table, exc.column, exc.rule, _limit_in_words(exc.rule, spec.fields.get(exc.column, {})), exc.exclude_before
        ) from exc


def carry_forward(table: str, existing: dict[str, Any]) -> dict[str, Any]:
    """The prior row minus its per_write columns: the one merge source for every portal update path, so an update that
    omits such a column sends no value (the writer stores NULL) instead of re-sending the stored one."""
    per_write = {name for name, spec in resolve_table_spec(table).fields.items() if spec.get("per_write")}
    return {k: v for k, v in existing.items() if k not in per_write}


def _report(table: str, results: list[LintResult]) -> None:
    for r in results:
        if r.outcome in ("finding", "error"):
            print(
                f"[REC_LINT_ADVISORY] {table}.{r.column} {r.kind} {r.outcome}: {r.message} -- "
                "the portal does not refuse; an unenforced residual owned by rec-5239",
                file=sys.stderr,
            )


def _run_producer_rules(
    table: str, projected: dict[str, Any], *, insert: bool, existing: dict[str, Any] | None
) -> tuple[LintResult, ...]:
    fields = resolve_table_spec(table).fields
    references = ((c, k) for c in sorted(reference_columns(fields)) for k in sorted(WRITER_REFERENCE_KINDS))
    targets = [*RowRules.from_projection(fields).producer_exemptions, *references]
    if not targets:
        return ()
    stored = existing or {}
    source = str(projected.get("source", stored.get("source")) or "")
    params, handlers = _producer_params(table, current().project_root), _producer_handlers(existing, source)
    results: list[LintResult] = []
    for column, kind in targets:
        handler = handlers.get(kind)
        if handler is None:
            raise ValueError(f"{table}.{column}: producer-side rule {kind!r} has no portal handler (fails closed)")
        value = projected.get(column)
        also = _ALSO_READS.get(kind, column)
        moved = value != stored.get(column) or projected.get(also, stored.get(also)) != stored.get(also)
        if not (insert or existing is None or moved):
            results.append(LintResult(column, kind, "skipped"))
            continue
        leg = params.get((column, kind), {})
        if leg.get("advisory") is not True:
            try:
                handler(column, value, leg)
            except ValueError:
                _report(table, results)
                raise
            results.append(LintResult(column, kind, "pass"))
            continue
        try:
            handler(column, value, leg)
            results.append(LintResult(column, kind, "pass"))
        except LintUnavailable as exc:
            results.append(LintResult(column, kind, "error", str(exc)))
        except ValueError as exc:
            results.append(LintResult(column, kind, "finding", str(exc)))
    _report(table, results)
    return tuple(results)


def gate_write(
    table: str, record: dict[str, Any], *, insert: bool, existing: dict[str, Any] | None = None
) -> tuple[LintResult, ...]:
    """Refuse *record* with the writer's own gate; never stricter than the writer. Returns each producer leg's result.

    A leg the contract declares advisory is reported (its result, one stderr line) and never refuses.

    insert=True (file_ops only: the writer allocates the key) evaluates every rule with no prior. insert=False
    (update_ops and caller-keyed write_ops upserts) evaluates undated rules only: dated legs stay the writer's alone,
    which binds them against the stored row.
    """
    spec = resolve_table_spec(table)
    projected = _project_ops_record(table, record)
    keyed = {**projected, spec.merge_key: f"{spec.entity_id_prefix or 'x-'}0"} if insert else projected
    try:
        schema_gate(keyed, table=table)
    except SchemaGateError as exc:
        raise ValueError(str(exc)) from exc
    _run_row_rules(table, keyed, insert=insert)
    return _run_producer_rules(table, projected, insert=insert, existing=existing)
