"""Schema helpers for the verdict chain's fixture persona (post_verdict and keyed_run read them).

The contracts and the index are read as YAML. Only a route in keyed_personas (executor-personas.yaml's fixture_kind.personas
plus the implemented verdict rows) has a schema here; any other route gets None, so a result for it is never judged against
a schema it does not have.
guidance_slots is the exception: it reads any persona's contract under the trusted root, fixture or not.
registry_key is the second whole-index read: it answers any personas row's registry_key, fixture or not.
trusted_root is where the whole chain asks for the project it reads (rec-5960).
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

from ontheloop.paths import ENV_VAR, ProjectPaths, contract_rel, current
from scripts.personas import persona_index

INDEX = persona_index.INDEX_REL
CONTRACTS = contract_rel("personas")
AGENT_KEY = re.compile(r"[a-z][a-z0-9_-]{0,63}")
LOCATION = re.compile(r"scripts/personas/(?:[a-z][a-z0-9_]*/)*[a-z][a-z0-9_]*\.py")
KINDS = {"input": "input_schema", "output": "output_schema"}
TRUSTED_SOURCES = frozenset({"argument", "env"})


class UntrustedProjectRoot(RuntimeError):
    """The active project was named by neither the caller nor the environment."""


def trusted(paths: ProjectPaths) -> ProjectPaths:
    """paths itself when its project was named, else UntrustedProjectRoot; a source the resolver adds later is refused."""
    if paths.source not in TRUSTED_SOURCES:
        raise UntrustedProjectRoot(
            f"the verdict chain reads no project found from the working directory (source {paths.source}); set {ENV_VAR}"
        )
    return paths


def trusted_project() -> ProjectPaths:
    """The active project, refused when it was found by walking up: on a runner that can be a pull request's tree."""
    return trusted(current())


def trusted_root(base: Path | None = None) -> Path:
    """The tree the verdict chain reads: base when the caller holds one, else the project that run.py named."""
    return base if base is not None else trusted_project().project_root


def _load(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None


def _index(root: Path) -> Any:
    try:
        return persona_index.load(root)
    except (OSError, ValueError):
        return None


def fixture_personas(root: Path) -> list[str]:
    doc = _index(root)
    block = doc.get("fixture_kind") if isinstance(doc, dict) else None
    names = block.get("personas") if isinstance(block, dict) else None
    return [str(n) for n in names] if isinstance(names, list) else []


def registry_key(root: Path, persona: str) -> str | None:
    doc = _index(root)
    rows = doc.get("personas") if isinstance(doc, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("persona") == persona:
            key = row.get("registry_key")
            return key if isinstance(key, str) and AGENT_KEY.fullmatch(key) else None
    return None


def keyed_personas(root: Path) -> list[str]:
    """The fixture_kind personas plus every verdict or apply_verdict row whose implementation status is implemented."""
    names = list(fixture_personas(root))
    doc = _index(root)
    rows = doc.get("personas") if isinstance(doc, dict) else None
    for row in rows if isinstance(rows, list) else []:
        impl = row.get("implementation") if isinstance(row, dict) else None
        if (
            isinstance(row, dict)
            and row.get("kind") in ("verdict", "apply_verdict")
            and isinstance(impl, dict)
            and impl.get("status") == "implemented"
            and str(row.get("persona")) not in names
        ):
            names.append(str(row["persona"]))
    return names


def bound_module(root: Path, persona: str) -> str | None:
    """The module an implemented verdict or apply_verdict row names as its location; None for any other row or place."""
    doc = _index(root)
    rows = doc.get("personas") if isinstance(doc, dict) else None
    if persona in fixture_personas(root) or persona not in keyed_personas(root):
        return None
    location = next(str(r["implementation"].get("location")) for r in rows or [] if r.get("persona") == persona)
    return location.removesuffix(".py").replace("/", ".") if LOCATION.fullmatch(location) else None


def load_bound(root: Path, persona: str) -> ModuleType | None:
    """That module, imported: how a shipped module reaches a persona's code that does not ship. None when none is bound."""
    module = bound_module(root, persona)
    return importlib.import_module(module) if module is not None else None


def _contract(root: Path, route_id: str) -> dict[str, Any] | None:
    if route_id not in keyed_personas(root):
        return None
    doc = _load(root / CONTRACTS / f"{route_id}.yaml")
    return doc if isinstance(doc, dict) else None


def schema_for(root: Path, route_id: str, kind: str) -> dict[str, Any] | None:
    contract = _contract(root, route_id)
    schema = contract.get(KINDS[kind]) if contract else None
    return schema if isinstance(schema, dict) else None


def failure_schema_for(root: Path, route_id: str) -> dict[str, Any] | None:
    contract = _contract(root, route_id)
    rows = contract.get("failure_outputs") if contract else None
    ids = [str(r["id"]) for r in rows or [] if isinstance(r, dict) and "id" in r]
    if not ids:
        return None
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["outcome", "failure", "detail"],
        "properties": {
            "outcome": {"const": "failure"},
            "failure": {"type": "string", "enum": ids},
            "detail": {"type": "string"},
        },
    }


_ROUTE = re.compile(r"^[a-z][a-z0-9_]*$")


def guidance_slots(root: Path, route_id: str) -> list[str]:
    """The guidance slots route_id's contract declares under root; [] when the contract or key is absent, else ValueError."""
    if not isinstance(route_id, str) or not _ROUTE.match(route_id):
        raise ValueError(f"route id {route_id!r} is off ^[a-z][a-z0-9_]*$")
    path = root / CONTRACTS / f"{route_id}.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"contract {path.name} is unreadable") from exc
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"contract {path.name} does not parse") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"contract {path.name} is not a mapping")
    if "guidance_slots" not in doc:
        return []
    slots = doc["guidance_slots"]
    if not isinstance(slots, list) or not all(isinstance(slot, str) for slot in slots):
        raise ValueError(f"contract {path.name} guidance_slots is not a list of strings")
    return list(slots)
