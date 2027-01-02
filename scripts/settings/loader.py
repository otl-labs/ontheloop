"""Resolve a setting in Decision 224 cl.3's precedence and report the winning layer (rec-5581).

load() validates the tracked settings file and the clone file against the registry schema and returns a frozen
Settings; Settings.get(key) walks the row's layers (flag, override variable, clone file, project file, built-in
default) and returns the value with its layer and source. A missing required setting fails only when read.
No vendor-variable export and no caching across load calls.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ontheloop.paths import roots
from scripts.settings.schema import (
    FILE_HOMES,
    FileRole,
    Row,
    Schema,
    SettingsError,
    describe_type,
    load_schema,
    parse_text,
    validate_document,
    value_matches,
)

SUBSTRATES = ("local", "ci", "cloud")
_INTEGER = re.compile(r"^-?[0-9]+$")
_BOOLEANS = {"true": True, "false": False, "1": True, "0": False}
_LOG = logging.getLogger("ontheloop.settings")


@dataclass(frozen=True)
class Resolved:
    value: Any
    layer: str
    source: str


@dataclass(frozen=True)
class Settings:
    """One load's settings. The files, the flags and the environment are read by load(); get() reads none of them again."""

    schema: Schema
    substrate: str
    project_file: Path
    clone_file: Path
    project_root: Path
    _project: Mapping[str, Any] = field(repr=False)
    _clone: Mapping[str, Any] = field(repr=False)
    _flags: Mapping[str, Any] = field(repr=False)
    _env: Mapping[str, str] = field(repr=False)

    def get(self, key: str) -> Resolved:
        row = self.schema.row_for_key(key)
        if row is None:
            raise SettingsError(f"{key}: not a setting in docs/contracts/project-configuration.yaml")
        if row.kind in ("secret", "private"):
            raise SettingsError(f"{key}: a {row.kind} setting is read through the secrets port, never the settings loader")
        if not row.file_homes:
            raise SettingsError(f"{key}: has no settings-file home; read it through the path resolver (ontheloop.paths)")
        for layer in self.schema.layers(row):
            found = self._layer(layer, key, row)
            if found is not None:
                return found
        raise SettingsError(self._missing(key, row))

    def _layer(self, layer: str, key: str, row: Row) -> Resolved | None:
        if layer == "flag":
            if key not in self._flags:
                return None
            value = self._flags[key]
            if not value_matches(row.type, value):
                raise SettingsError(f"flag {key}: must be {describe_type(row.type)}")
            return Resolved(value, "flag", key)
        if layer == "override_variable":
            return self._from_env(key, row)
        if layer == "clone_file":
            found, value = _lookup(self._clone, key)
            return Resolved(value, "clone_file", str(self.clone_file)) if found else None
        if layer == "project_file":
            found, value = _lookup(self._project, key)
            return Resolved(value, "project_file", str(self.project_file)) if found else None
        if layer == "built_in_default":
            value = row.default_cloud if self.substrate == "cloud" else row.default_local
            return Resolved(value, "built_in_default", "registry") if value is not None else None
        raise SettingsError(f"{key}: unknown layer {layer!r} in the registry")

    def _from_env(self, key: str, row: Row) -> Resolved | None:
        name = row.variable
        if not name or row.type in ("list", "mapping"):
            return None
        text = self._env.get(name)
        if not text:
            return None
        return Resolved(_coerce(name, row, text), "override_variable", name)

    def _home(self, row: Row) -> tuple[str, str]:
        homes = row.homes.get(self.substrate) or row.homes.get("local") or ()
        name = next((h for h in homes if h in FILE_HOMES), None) or next(iter(sorted(row.file_homes)))
        path = self.project_file if name == "project_file" else self.clone_file
        try:
            return name, str(path.relative_to(self.project_root))
        except ValueError:
            return name, str(path)

    def _missing(self, key: str, row: Row) -> str:
        _, where = self._home(row)
        aw = row.applies_when
        if aw == "always":
            why = "it is required"
        elif isinstance(aw, Mapping) and "cloud" in aw:
            vendor = aw["cloud"]
            if _selected_cloud(self._project, vendor):
                why = f"it is required because cloud {vendor} is selected"
            else:
                hint = f"add `clouds: {{{vendor}: {{}}}}`"
                why = f"it is required only when cloud {vendor} is selected; cloud {vendor} is not selected ({hint})"
        elif isinstance(aw, Mapping) and {"port", "adapter"} <= set(aw):
            port, adapter = aw["port"], aw["adapter"]
            try:
                chosen = self.get(f"ports.{port}.adapter").value
            except SettingsError:
                chosen = None
            if chosen == adapter:
                why = f"it is required because adapter {adapter} is selected for port {port}"
            else:
                why = (
                    f"it is not required unless adapter {adapter} is selected for port {port}, and that selection is not made"
                )
        else:
            why = "its registry row does not say when it is required (applies_when)"
        return f"{key}: no value; set it in {where}; {why}"


def _lookup(data: Mapping[str, Any], key: str) -> tuple[bool, Any]:
    node: Any = data
    for part in key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return False, None
        node = node[part]
    return (node is not None), node


def _selected_cloud(project: Mapping[str, Any], vendor: str) -> bool:
    clouds = project.get("clouds")
    return isinstance(clouds, Mapping) and isinstance(clouds.get(vendor), Mapping)


def _coerce(name: str, row: Row, text: str) -> Any:
    value: Any = text
    if row.type == "integer":
        if not _INTEGER.match(text):
            raise SettingsError(f"variable {name}: must be an integer")
        value = int(text)
    elif row.type == "boolean":
        if text not in _BOOLEANS:
            raise SettingsError(f"variable {name}: must be true, false, 1 or 0")
        value = _BOOLEANS[text]
    if not value_matches(row.type, value):
        raise SettingsError(f"variable {name}: must be {describe_type(row.type)}")
    return value


def _paths(project_root: str | os.PathLike[str] | None, env: Mapping[str, str] | None) -> roots.ProjectPaths:
    return roots.current(env=env) if project_root is None else roots.resolve(project_root, env=env)


def _read(path: Path, role: FileRole, schema: Schema, required: bool) -> tuple[dict[str, Any], list[str], list[str]]:
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError) as exc:
        return {}, [f"{path.name}: cannot be read ({type(exc).__name__})"], []
    if text is None:
        return {}, [f"{path}: settings file not found"] if required else [], []
    data, parse_findings = parse_text(text, path.name)
    if parse_findings:
        return {}, parse_findings, []
    findings, warnings = validate_document(data, role, schema)
    label = path.name
    return (data if isinstance(data, dict) else {}), [f"{label}: {f}" for f in findings], [f"{label}: {w}" for w in warnings]


def _flag_findings(schema: Schema, flags: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    for key in flags:
        row = schema.row_for_key(key)
        if row is None or row.type is None or row.kind not in ("project", "machine") or not row.file_homes:
            out.append(f"flag {key}: not a settable project or machine setting")
        elif "flag" not in schema.layers(row):
            out.append(f"flag {key}: the row's layers exclude flag")
    return out


def load(
    project_root: str | os.PathLike[str] | None = None,
    *,
    flags: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    substrate: str = "local",
    schema: Schema | None = None,
) -> Settings:
    if substrate not in SUBSTRATES:
        raise SettingsError(f"substrate {substrate!r} is not one of {SUBSTRATES}")
    paths = _paths(project_root, env)
    sch = schema if schema is not None else load_schema(roots.release_root(paths))
    clone_path = paths.runtime_root / "config.yaml"
    project, errors, _ = _read(paths.project_file, "project_file", sch, required=True)
    clone, clone_errors, warnings = _read(clone_path, "clone_file", sch, required=False)
    errors += clone_errors
    errors += _flag_findings(sch, flags or {})
    if errors:
        raise SettingsError("invalid settings:\n" + "\n".join(f"  {e}" for e in errors))
    for warning in warnings:
        _LOG.warning("%s", warning)
    return Settings(
        schema=sch,
        substrate=substrate,
        project_file=paths.project_file,
        clone_file=clone_path,
        project_root=paths.project_root,
        _project=project,
        _clone=clone,
        _flags=dict(flags or {}),
        _env=dict(os.environ if env is None else env),
    )
