"""The ops_recommendations-only legs of validate_ops_rule_source (rec-4158; moved from the entry module).

Two surviving copies of the contract's rules stay honest here: config/agent/data_quality/ops.yaml, a DQ backstop with
no write-time role that is never stricter than the contract (one-way), and the status vocabularies the writer and the
RecRecord read model carry. The rec-6158 legs hold the writer's open and resolved sets, the rec model's effort, priority,
status and risk lists, the persona output-schema enums and the status literals in the reader SQL equal to the contract.
Every source is read by ast, yaml or text, never imported.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import yaml

from scripts import contract_rules
from scripts.paths import contract_rel, role_rel

_STATUS_SOURCES = (
    "src/common/ducklake_scd2_schema.py",
    "src/schemas/rec.py",
)
_NAMED_READS = "src/common/ducklake_named_reads.py"
_PERSONA_ENUMS = {
    "plan_agent": ("effort", "priority", "risk"),
    "implement_agent": ("effort", "priority", "risk"),
    "code_reviewer": ("effort", "risk"),
}
_PAYLOAD_FIELDS = ("effort", "priority", "status", "risk")
_STATUS_EQ = re.compile(r"""\bstatus"?\s*(?:=|<>|!=)\s*'([^']*)'""")
_STATUS_IN = re.compile(r"""\bstatus"?\s+(?:NOT\s+)?IN\s*\(([^)]*)\)""", re.IGNORECASE)


def _leg(intent: dict[str, Any], kind: str) -> dict[str, Any]:
    value = intent.get(kind)
    return value if isinstance(value, dict) else {}


def _since(intent: dict[str, Any], kind: str) -> str | None:
    since = _leg(intent, kind).get("exclude_before")
    return None if since is None else str(since)


def _has_write_time_key(node: Any) -> bool:
    if isinstance(node, dict):
        return "write_time" in node or any(_has_write_time_key(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_write_time_key(v) for v in node)
    return False


def _ops_yaml_tests(doc: dict[str, Any]) -> tuple[dict[str, list[tuple[str, dict[str, Any]]]], list[str]]:
    columns = (((doc.get("tables") or {}).get("ops_recommendations") or {}).get("columns")) or {}
    out: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    malformed: list[str] = []
    for column, spec in columns.items():
        for test in (spec or {}).get("tests") or []:
            params: Any
            if isinstance(test, str):
                name, params = test, {}
            elif isinstance(test, dict) and len(test) == 1:
                name, params = next(iter(test.items()))
            else:
                malformed.append(f"ops.yaml {column}: test entry {test!r} must be a name or a single-key mapping")
                continue
            params = params if isinstance(params, dict) else {}
            if params.get("enforced", True) is not False:
                out.setdefault(column, []).append((name, params))
    return out, malformed


def _never_stricter(where: str, name: str, params: dict[str, Any], intent: dict[str, Any]) -> list[str]:
    if name == "not_null":
        if not contract_rules.not_null_declared(intent.get("not_null")):
            return [f"{where}: stricter than the contract (no not_null rule declared)"]
        since, dq_since = _since(intent, "not_null"), params.get("exclude_before")
        if since is not None and (dq_since is None or str(dq_since) < since):
            return [f"{where}: exclude_before is earlier than the contract's not_null date {since}"]
    elif name == "accepted_values":
        declared = _leg(intent, "accepted_values").get("values")
        if declared is None or not set(params.get("values") or []) <= set(declared):
            return [f"{where}: values are not a subset of the contract's accepted_values"]
        since, dq_since = _since(intent, "accepted_values"), params.get("exclude_before")
        if since is not None and (dq_since is None or str(dq_since) < since):
            return [f"{where}: exclude_before is earlier than the contract's accepted_values date {since}"]
    return []


def _ops_yaml_errors(root: Path, intents: dict[str, dict[str, Any]]) -> list[str]:
    """ops.yaml has no write-time role and, on ops_recommendations, no DQ-enforced test stricter than the contract."""
    doc = yaml.safe_load((root / role_rel("data_quality") / "ops.yaml").read_text(encoding="utf-8")) or {}
    errors = (
        ["ops.yaml: a `write_time` key remains; the portal reads no rule from this file"] if _has_write_time_key(doc) else []
    )
    tests_by_column, malformed = _ops_yaml_tests(doc)
    errors.extend(malformed)
    for column, tests in tests_by_column.items():
        intent = intents.get(column)
        for name, params in tests:
            where = f"ops.yaml {column}.{name}"
            if intent is None:
                if name in ("not_null", "accepted_values"):
                    errors.append(f"{where}: test on a column the contract does not declare")
                continue
            errors.extend(_never_stricter(where, name, params, intent))
    return errors


def _literal_strings(node: ast.AST) -> list[str] | None:
    if isinstance(node, ast.Call) and node.args:
        node = node.args[0]
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None
    return sorted(str(v) for v in value) if isinstance(value, (set, frozenset, list, tuple)) else None


def _module_assign(tree: ast.Module, name: str) -> ast.AST | None:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return node.value
    return None


def _scd2_set(root: Path, key: str) -> list[str] | None:
    tree = ast.parse((root / _STATUS_SOURCES[0]).read_text(encoding="utf-8"))
    table = _module_assign(tree, "STATUS_TRANSITIONS")
    if not isinstance(table, ast.Dict):
        return None
    for table_key, value in zip(table.keys, table.values):
        if isinstance(table_key, ast.Constant) and table_key.value == "ops_recommendations" and isinstance(value, ast.Dict):
            for inner_key, inner in zip(value.keys, value.values):
                if isinstance(inner_key, ast.Constant) and inner_key.value == key and isinstance(inner, ast.Name):
                    target = _module_assign(tree, inner.id)
                    return _literal_strings(target) if target is not None else None
    return None


def _scd2_status(root: Path) -> list[str] | None:
    return _scd2_set(root, "enforced")


def _model_status(root: Path) -> list[str] | None:
    tree = ast.parse((root / _STATUS_SOURCES[1]).read_text(encoding="utf-8"))
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "RecRecord"):
        for stmt in cls.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "status":
                for node in ast.walk(stmt.annotation):
                    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "Literal":
                        members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
                        return _literal_strings(ast.List(members))
    return None


def _status_errors(root: Path, intents: dict[str, dict[str, Any]]) -> list[str]:
    declared = sorted(_leg(intents.get("status", {}), "accepted_values").get("values") or [])
    errors = []
    for label, reader in (
        ("STATUS_TRANSITIONS enforced set", _scd2_status),
        ("RecRecord status Literal", _model_status),
    ):
        found = reader(root)
        if found is None:
            errors.append(f"status vocabulary: could not read the {label} by ast")
        elif found != declared:
            errors.append(f"status vocabulary: the contract's {declared} differs from the {label} {found}")
    return errors


def _accepted(intents: dict[str, dict[str, Any]], field: str) -> list[str]:
    return sorted(str(v) for v in _leg(intents.get(field, {}), "accepted_values").get("values") or [])


def _status_sets_errors(root: Path, raw_fields: dict[str, Any], intents: dict[str, dict[str, Any]]) -> list[str]:
    src = _STATUS_SOURCES[0]
    sets = (raw_fields.get("status") or {}).get("status_sets")
    vocab = set(_accepted(intents, "status"))
    where = "status_sets in the contract"
    if not isinstance(sets, dict) or set(sets) != {"open", "resolved"}:
        return [f"status sets: {where} must be a mapping with exactly the keys open and resolved"]
    if not all(isinstance(v, list) and all(isinstance(i, str) for i in v) for v in sets.values()):
        return [f"status sets: {where} must hold lists of strings"]
    errors = []
    if set(sets["open"]) & set(sets["resolved"]):
        errors.append(f"status sets: {where} overlap")
    if not (set(sets["open"]) | set(sets["resolved"])) <= vocab:
        errors.append(f"status sets: {where} hold a value outside the status vocabulary {sorted(vocab)}")
    for key, declared in (("active", sets["open"]), ("resolved", sets["resolved"])):
        found = _scd2_set(root, key)
        if found is None:
            errors.append(f"status sets: could not read the STATUS_TRANSITIONS {key} set in {src} by ast")
        elif found != sorted(declared):
            errors.append(f"status sets: the contract's {sorted(declared)} differs from {src} {key} set {found}")
    return errors


def _payload_field_values(node: ast.AST) -> tuple[list[str] | None, list[str] | None]:
    """The Literal members and the DqAcceptedValues values of one Annotated[...] annotation, None where absent."""
    literal: list[str] | None = None
    accepted: list[str] | None = None
    if not (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "Annotated"):
        return None, None
    items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    for item in items:
        if isinstance(item, ast.Subscript) and isinstance(item.value, ast.Name) and item.value.id == "Literal":
            members = item.slice.elts if isinstance(item.slice, ast.Tuple) else [item.slice]
            literal = _literal_strings(ast.List(members))
        elif isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id == "DqAcceptedValues":
            for kw in item.keywords:
                if kw.arg == "values":
                    accepted = _literal_strings(kw.value)
    return literal, accepted


def _rec_model_errors(root: Path, intents: dict[str, dict[str, Any]]) -> list[str]:
    src = _STATUS_SOURCES[1]
    tree = ast.parse((root / src).read_text(encoding="utf-8"))
    annotations: dict[str, ast.AST] = {}
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "RecPayload"):
        for stmt in cls.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                annotations[stmt.target.id] = stmt.annotation
    errors = []
    for field in _PAYLOAD_FIELDS:
        declared = _accepted(intents, field)
        if field not in annotations:
            errors.append(f"rec vocabulary: RecPayload.{field} is missing from {src}")
            continue
        literal, accepted = _payload_field_values(annotations[field])
        for half, found in (("Literal", literal), ("DqAcceptedValues", accepted)):
            if found is None:
                errors.append(f"rec vocabulary: could not read the RecPayload.{field} {half} in {src} by ast")
            elif found != declared:
                errors.append(
                    f"rec vocabulary: the contract's {declared} differs from RecPayload.{field} {half} {found} in {src}"
                )
    return errors


def _enum_occurrences(node: Any, key: str) -> list[Any]:
    found: list[Any] = []
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key and isinstance(value, dict) and "enum" in value:
                found.append(value["enum"])
            found.extend(_enum_occurrences(value, key))
    elif isinstance(node, list):
        for value in node:
            found.extend(_enum_occurrences(value, key))
    return found


def _persona_errors(root: Path, intents: dict[str, dict[str, Any]]) -> list[str]:
    errors = []
    for persona, keys in _PERSONA_ENUMS.items():
        rel = contract_rel(f"personas/{persona}.yaml")
        try:
            doc = yaml.safe_load((root / rel).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            errors.append(f"rec vocabulary: could not read {rel}: {exc}")
            continue
        for key in keys:
            declared = _accepted(intents, key)
            occurrences = _enum_occurrences(doc, key)
            if not occurrences:
                errors.append(f"rec vocabulary: no {key} enum found in {rel}")
            for enum in occurrences:
                if not isinstance(enum, list):
                    errors.append(f"rec vocabulary: the {key} enum in {rel} is not a list")
                elif sorted(str(v) for v in enum) != declared:
                    errors.append(f"rec vocabulary: the contract's {declared} differs from the {key} enum {enum} in {rel}")
    return errors


def _named_read_errors(root: Path, intents: dict[str, dict[str, Any]]) -> list[str]:
    vocab = set(_accepted(intents, "status"))
    text = (root / _NAMED_READS).read_text(encoding="utf-8")
    values = _STATUS_EQ.findall(text)
    for group in _STATUS_IN.findall(text):
        values.extend(re.findall(r"'([^']*)'", group))
    return [
        f"rec vocabulary: status literal '{v}' in {_NAMED_READS} is not a contract status {sorted(vocab)}"
        for v in sorted(set(values) - vocab)
    ]


def binding_errors(root: Path, raw_fields: dict[str, Any], intents: dict[str, dict[str, Any]]) -> list[str]:
    return [
        *_ops_yaml_errors(root, intents),
        *_status_errors(root, intents),
        *_status_sets_errors(root, raw_fields, intents),
        *_rec_model_errors(root, intents),
        *_persona_errors(root, intents),
        *_named_read_errors(root, intents),
    ]
