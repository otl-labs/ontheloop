"""The persona index as one document: executor-personas.yaml joined with this project's own part (Decision 301 cl.1).

The contract holds the grammar and the personas that ship; the instance part (path role persona_index_instance) holds the
personas only this project has, the two closed lists of ungated personas, and the roadmap criterion that owns each binding
still to be built. Every reader of the index goes through load(). A project with no part of its own reads the shipped one
alone. A part that is unreadable, off its shape, or at odds with the other raises ValueError. Imports no pydantic: two
jobs of the verdict workflow install none. Field semantics: executor-personas.yaml instance_part.
"""

from __future__ import annotations

import copy
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ontheloop.paths import contract_rel
from ontheloop.paths.at_ref import rel_in_table
from ontheloop.paths.roles import PathRoleError, shipped_roles
from ontheloop.paths.roots import files

INDEX_REL = contract_rel("executor-personas.yaml")
INSTANCE_ROLE = "persona_index_instance"
_KEYS = {"fixture_personas": list, "apply_verdict_personas": list, "personas": list, "owning_items": dict}
_OWNED = {"personas", "capabilities"}


def rel(name: str) -> str:
    """A shipped role's path in any tree, a directory's with its trailing slash. Callers join it onto the root they trust.

    It reads the resolver's own table and resolves no project, so no tree can change what a reviewer reads.
    """
    found = rel_in_table(shipped_roles(), name, PurePosixPath(files().project_file).parent.as_posix())
    if found is None:
        raise PathRoleError(f"the shipped role table names no project path {name}")
    return found


def rels() -> tuple[str, str]:
    """The two parts' paths in any tree, shipped first. Needs no active project: callers pass the root they trust."""
    return INDEX_REL, rel(INSTANCE_ROLE)


def _rows(doc: Any, key: str, where: str) -> list[dict[str, Any]]:
    rows = doc.get(key) if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"{where}: {key} is not a list of mappings")
    return rows


def _checked(own: Any, where: str) -> dict[str, Any]:
    if not isinstance(own, dict) or set(own) != set(_KEYS):
        raise ValueError(f"{where}: must hold exactly {sorted(_KEYS)}")
    for key, kind in _KEYS.items():
        if not isinstance(own[key], kind):
            raise ValueError(f"{where}: {key} is not a {kind.__name__}")
    owned = own["owning_items"]
    if set(owned) != _OWNED or not all(isinstance(owned[k], dict) for k in _OWNED):
        raise ValueError(f"{where}: owning_items must hold exactly {sorted(_OWNED)}, each a mapping")
    return own


def _give_owner(holder: dict[str, Any], items: dict[str, Any], name: Any, what: str, where: str) -> None:
    if "owning_item" in holder:
        raise ValueError(f"{where}: the shipped part names an owning_item for {what} {name!r}")
    if name in items:
        holder["owning_item"] = items[name]


def join(shipped: Any, own: Any) -> dict[str, Any]:
    """Both parts as the one document the readers and the model take, the shipped personas first."""
    index_rel, own_rel = rels()
    own = _checked(own, own_rel)
    out = copy.deepcopy(shipped)
    rows = _rows(out, "personas", index_rel)
    fixture = out.get("fixture_kind")
    if not isinstance(fixture, dict) or "personas" in fixture or "apply_verdict_personas" in out:
        raise ValueError(f"{index_rel}: the lists of fixture and apply_verdict personas belong in {own_rel}")
    both = sorted({str(r.get("persona")) for r in rows} & {str(r.get("persona")) for r in _rows(own, "personas", own_rel)})
    if both:
        raise ValueError(f"{own_rel}: repeats the shipped personas {both}")
    pending = {str(r.get("persona")): r["implementation"] for r in rows if _pending(r)}
    vocabulary = out.get("capability_vocabulary")
    capabilities = {str(c.get("id")): c for c in _rows(vocabulary, "capabilities", index_rel)}
    for what, known in (("personas", pending), ("capabilities", capabilities)):
        if unknown := sorted(set(map(str, own["owning_items"][what])) - set(known)):
            raise ValueError(f"{own_rel}: owning_items.{what} names {unknown}, which the shipped part does not leave open")
    for name, implementation in pending.items():
        _give_owner(implementation, own["owning_items"]["personas"], name, "persona", index_rel)
    for name, capability in capabilities.items():
        bindings = capability.get("binding", {})
        if not isinstance(bindings, dict) or not all(isinstance(b, dict) for b in bindings.values()):
            raise ValueError(f"{index_rel}: the binding of capability {name!r} is not a mapping of mappings")
        for binding in bindings.values():
            _give_owner(binding, own["owning_items"]["capabilities"], name, "capability", index_rel)
    fixture["personas"] = list(own["fixture_personas"])
    out["apply_verdict_personas"] = list(own["apply_verdict_personas"])
    rows.extend(copy.deepcopy(own["personas"]))
    return out


def _pending(row: dict[str, Any]) -> bool:
    implementation = row.get("implementation")
    return isinstance(implementation, dict) and implementation.get("status") == "pending"


def _read(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} does not parse: {exc}") from exc


def load_parts(root: Path) -> tuple[Any, Any]:
    """The raw (shipped, own) parts of the tree at root; own is None when the project has no such file."""
    index_rel, own_rel = rels()
    own = root / own_rel
    shipped = _read(root / index_rel)
    if not own.exists():
        return shipped, None
    doc = _read(own)
    return shipped, {} if doc is None else doc


def load(root: Path) -> Any:
    """The index of the tree at root. OSError when a part cannot be read, ValueError when one is wrong."""
    shipped, own = load_parts(root)
    if own is not None:
        return join(shipped, own)
    if isinstance(shipped, dict) and isinstance(shipped.get("fixture_kind"), dict):
        shipped["fixture_kind"].setdefault("personas", [])
    return shipped
