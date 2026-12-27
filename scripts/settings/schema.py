"""The settings schema, read from docs/contracts/project-configuration.yaml and never restated (rec-5581).

Each project and machine row of the registry carries a type (and optionally layers); settings_file names the version
key. validate_document checks a parsed tracked file or clone file against them and returns findings (errors) and
warnings as strings that name the dotted key and never echo a value. Stdlib, PyYAML and scripts.paths only; nothing
at import reads a file or raises (moves into ontheloop with scripts/paths, Decision 292 cl.5).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

from scripts.paths.roots import CONTRACT_REL, current

FILE_HOMES = ("project_file", "clone_file")
FileRole = Literal["project_file", "clone_file"]
_PORT_SEGMENT = re.compile(r"^[a-z0-9_]+$")
_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_NAMED_TYPES = ("string", "integer", "boolean", "list", "mapping")
_MERGE_TAG = "tag:yaml.org,2002:merge"
# What PyYAML's own constructors let through for a value that does not fit its tag, such as the date 2026-13-45.
_BAD_VALUE = (ValueError, LookupError, ArithmeticError, AttributeError, TypeError)


class SettingsError(Exception):
    """A settings file or a requested setting is invalid; the message names the key and never a value."""


@dataclass(frozen=True)
class SettingsFileSpec:
    version_key: str
    versions: tuple[int, ...]
    clone_file_unknown_keys: str


@dataclass(frozen=True)
class Row:
    id: str
    kind: str
    type: Any
    homes: Mapping[str, tuple[str, ...]]
    variable: str | None
    default_local: Any
    default_cloud: Any
    layers_use: tuple[str, ...] | None
    applies_when: Any

    @property
    def segments(self) -> tuple[str, ...]:
        return tuple(self.id.split("."))

    @property
    def file_homes(self) -> frozenset[str]:
        return frozenset(h for hs in self.homes.values() for h in hs if h in FILE_HOMES)

    def matches(self, path: tuple[str, ...]) -> bool:
        mine = self.segments
        return len(path) == len(mine) and _segments_fit(path, mine)

    def has_prefix(self, path: tuple[str, ...]) -> bool:
        mine = self.segments
        return len(path) < len(mine) and _segments_fit(path, mine[: len(path)])


def _segments_fit(path: tuple[str, ...], pattern: tuple[str, ...]) -> bool:
    return all(p == q or (q == "<port>" and bool(_PORT_SEGMENT.match(p))) for p, q in zip(path, pattern, strict=True))


@dataclass(frozen=True)
class Schema:
    rows: tuple[Row, ...]
    precedence: tuple[str, ...]
    settings_file: SettingsFileSpec

    def row_for_key(self, key: str) -> Row | None:
        return self.row_for_path(tuple(key.split(".")))

    def row_for_path(self, path: tuple[str, ...]) -> Row | None:
        return next((r for r in self.rows if r.matches(path)), None)

    def has_prefix(self, path: tuple[str, ...]) -> bool:
        return any(r.has_prefix(path) for r in self.rows)

    def layers(self, row: Row) -> tuple[str, ...]:
        return row.layers_use if row.layers_use is not None else self.precedence


def _row(raw: Mapping[str, Any]) -> Row:
    homes: dict[str, tuple[str, ...]] = {}
    for substrate, value in (raw.get("homes") or {}).items():
        homes[substrate] = () if value is None else tuple(value) if isinstance(value, list) else (value,)
    layers = raw.get("layers")
    defaults = raw["defaults"]
    return Row(
        id=raw["id"],
        kind=raw["kind"],
        type=raw.get("type"),
        homes=homes,
        variable=raw.get("variable"),
        default_local=defaults["local"],
        default_cloud=defaults["cloud"],
        layers_use=tuple(layers["use"]) if layers else None,
        applies_when=raw["applies_when"],
    )


def schema_from_contract(body: Mapping[str, Any]) -> Schema:
    spec = body["settings_file"]
    return Schema(
        rows=tuple(_row(s) for s in body["settings"]),
        precedence=tuple(body["precedence"]["project_and_machine"]),
        settings_file=SettingsFileSpec(
            spec["version_key"], tuple(spec["versions"]), spec.get("clone_file_unknown_keys", "warn")
        ),
    )


def load_schema(release_root: Path) -> Schema:
    path = Path(release_root) / CONTRACT_REL
    try:
        body = yaml.safe_load(path.read_text(encoding="utf-8"))
        return schema_from_contract(body)
    except (OSError, yaml.YAMLError, RecursionError, *_BAD_VALUE) as exc:
        raise SettingsError(f"cannot read the settings schema from {path}: {type(exc).__name__}") from exc


def value_matches(row_type: Any, value: Any) -> bool:
    if isinstance(row_type, Mapping):
        enum = row_type.get("enum")
        return isinstance(enum, (list, tuple)) and isinstance(value, str) and value in enum
    if row_type == "string":
        return isinstance(value, str)
    if row_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if row_type == "boolean":
        return isinstance(value, bool)
    if row_type == "list":
        return isinstance(value, list)
    if row_type == "mapping":
        return isinstance(value, Mapping)
    return False


def describe_type(row_type: Any) -> str:
    if isinstance(row_type, Mapping):
        return f"one of {list(row_type.get('enum', []))}"
    return f"a {row_type}"


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects a duplicate mapping key, refuses a << merge key and says where a value cannot be built."""

    def construct_object(self, node: yaml.Node, deep: bool = False) -> Any:
        try:
            return super().construct_object(node, deep=deep)
        except _BAD_VALUE:
            kind = str(node.tag).rpartition(":")[2]
            raise yaml.constructor.ConstructorError(
                None, None, f"not a valid {kind} (quote the value if it is text)", node.start_mark
            ) from None

    def construct_mapping(self, node: yaml.Node, deep: bool = False) -> dict[Any, Any]:
        if isinstance(node, yaml.MappingNode):
            seen: set[Any] = set()
            for key_node, _ in node.value:
                if key_node.tag == _MERGE_TAG:
                    raise yaml.constructor.ConstructorError(None, None, "a merge key is not allowed", key_node.start_mark)
                key = self.construct_object(key_node, deep=True)
                try:
                    duplicate = key in seen
                    seen.add(key)
                except TypeError:
                    raise yaml.constructor.ConstructorError(
                        None, None, "a mapping key must be a scalar", key_node.start_mark
                    ) from None
                if duplicate:
                    shown = key if isinstance(key, str) else "(non-string)"
                    raise yaml.constructor.ConstructorError(None, None, f"duplicate key {shown!r}", key_node.start_mark)
        return super().construct_mapping(node, deep=deep)


def parse_text(text: str, label: str) -> tuple[Any, list[str]]:
    """Parse settings text; a parse error is one finding naming the file, line and column, never the source line."""
    try:
        return yaml.load(text, Loader=_StrictLoader), []  # noqa: S506 - the loader subclasses SafeLoader
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark is not None else ""
        problem = getattr(exc, "problem", None) or "invalid YAML"
        return None, [f"{label}: cannot parse{where}: {problem}"]
    except RecursionError:
        return None, [f"{label}: cannot parse: nested too deeply"]


def _version_findings(data: Mapping[Any, Any], spec: SettingsFileSpec) -> list[str]:
    key = spec.version_key
    if key not in data:
        return [f"missing '{key}' (add '{key}: {max(spec.versions)}' as the first line)"]
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        return [f"{key}: must be an integer"]
    if value > max(spec.versions):
        return [f"{key}: is newer than this release supports; upgrade ontheloop"]
    if value not in spec.versions:
        return [f"{key}: is not a supported version (supported: {list(spec.versions)})"]
    return []


class _Walker:
    def __init__(self, schema: Schema, role: FileRole) -> None:
        self.schema = schema
        self.role = role
        self.findings: list[str] = []
        self.warnings: list[str] = []

    def walk(self, node: Mapping[Any, Any], prefix: tuple[str, ...]) -> None:
        for key, value in node.items():
            if not prefix and key == self.schema.settings_file.version_key:
                continue
            if not isinstance(key, str):
                where = ".".join(prefix) or "the top level"
                self.findings.append(f"{where}: a non-string key (quote a bare on, off, yes, no or number key)")
                continue
            path = (*prefix, key)
            dotted = ".".join(path)
            row = self.schema.row_for_path(path)
            if row is not None:
                self.leaf(row, dotted, value)
            elif self.schema.has_prefix(path):
                self.prefix(path, dotted, key, value)
            elif self.role == "clone_file" and self.schema.settings_file.clone_file_unknown_keys == "warn":
                self.warnings.append(f"{dotted}: unknown key")
            else:
                self.findings.append(f"{dotted}: unknown key")

    def prefix(self, path: tuple[str, ...], dotted: str, key: str, value: Any) -> None:
        if value is None:
            self.findings.append(f"{dotted}: is empty and selects nothing; use `{key}: {{}}`")
        elif not isinstance(value, Mapping):
            self.findings.append(f"{dotted}: must be a mapping")
        else:
            self.walk(value, path)

    def leaf(self, row: Row, dotted: str, value: Any) -> None:
        if row.kind in ("secret", "private"):
            if self.role == "clone_file":
                self.findings.append(f"{dotted}: a {row.kind} setting is never set in the clone file")
            elif not (isinstance(value, str) and _VARIABLE.fullmatch(value)):
                self.findings.append(f"{dotted}: must name the variable that carries the {row.kind} value, never the value")
            return
        homes = row.file_homes
        if not homes:
            self.findings.append(f"{dotted}: has no file home; it is not set in a settings file")
            return
        if self.role == "project_file" and "project_file" not in homes:
            self.findings.append(f"{dotted}: is a {row.kind} setting homed in clone_file; set it in the clone file")
            return
        if self.role == "clone_file" and "clone_file" not in self.schema.layers(row):
            self.findings.append(f"{dotted}: its layers ({', '.join(self.schema.layers(row))}) exclude clone_file")
            return
        if row.type is not None and not value_matches(row.type, value):
            self.findings.append(f"{dotted}: must be {describe_type(row.type)}")


def validate_document(data: Any, file_role: FileRole, schema: Schema | None = None) -> tuple[list[str], list[str]]:
    """Return (findings, warnings) for a parsed tracked file (project_file) or clone file (clone_file)."""
    if file_role not in FILE_HOMES:
        raise ValueError(f"file_role must be one of {FILE_HOMES}")
    sch = schema if schema is not None else load_schema(current().release_root)
    if not isinstance(data, Mapping):
        return ["the top level must be a mapping"], []
    walker = _Walker(sch, file_role)
    walker.findings.extend(_version_findings(data, sch.settings_file))
    walker.walk(data, ())
    return walker.findings, walker.warnings
