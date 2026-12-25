"""The shipped form of a contract (rec-6738): its text without what is this repository's own.

shipped_contract(name) is what a build calls: it refuses a contract whose release-classification row is not
release_schema_defaults (a split row still holds this repository's own content), and one whose shipped form still names
something of this repository's (own_names). unshippable() asks the same of every contract with that row, for the
release-classification check. shipped_form(name, text) is the change itself, text in and text out: HISTORY lists become
empty lists, so the strict models that require the key still load the file, and OWN_VALUES are taken out or replaced. A
shipped form is build output: never write one into the tree, where the lost-row guard reads the history.

own_names does not judge paths outside bin/, tests/ and the declared source roots: those are cross-references, not code an
adopter would run.

A path is dotted keys from the top of the file; `*` is every value of a mapping or a list.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import yaml

from scripts import contract_rules
from scripts.checks import registry
from scripts.checks._source_roots import SourceRootsError, require_source_roots
from scripts.checks.contracts import release_table
from scripts.paths import CONTRACTS_REL, ProjectPaths, contract, contract_rel, current

HISTORY = ("amendment_log", "previous_versions", "fields.*.amendment_log")
# Blocks that hold this repository's own values, per contract. A path stays after its block has moved out, so that the
# block cannot come back unseen.
OWN_BLOCKS: dict[str, tuple[str, ...]] = {
    "contract-population.yaml": (
        "ratchet.grandfathered_max",
        "ratchet.status_active_max",
        "ratchet.raisability_asymmetry",
        "amendment_log_retention.exempt_files",
        "amendment_log_retention.exempt_files_reason",
    ),
    "data-modeling-standard.yaml": ("arrival_expectations.tables",),
    "project-configuration.yaml": ("settings.*.this_repository",),
}
# When and how this repository settled a contract: None takes the key out, a string replaces the value where the contract
# model requires one.
OWN_VALUES: dict[str, str | None] = {
    "contract.ratified_at": None,
    "contract.ratified_via": "the upstream repository",
    "contract.provisional_v0": None,
    "contract.governance.principal_classes": None,
    "ratified_at": None,
    "ratified_via": None,
    "landed_by": None,
    "last_updated": None,
    "decisions_cited": None,
}
# validate_glossary reads the Decision that ratified the glossary out of this value.
KEPT = frozenset({("glossary.yaml", "contract.ratified_via")})
# What reads as the adopter's own, or as nothing, in an adopter's repository. "Decision N" is not here: it has an otl form.
_OWN_NAMES = (
    ("a recommendation", re.compile(r"\brec-\d+\b")),
    ("a plan", re.compile(r"\bPLAN-[a-z0-9][a-z0-9-]*")),
    ("a roadmap item", re.compile(r"\bT-?\d+\.\d+[a-z]?\b")),
    ("a candidate decision", re.compile(r"\bCD\.\d+\b")),
    ("this repository", re.compile(r"\bthis repo(?:sitory)?\b", re.IGNORECASE)),
)
_WORD = re.compile(r"(?<![\w./-])\w+")
_HISTORY_KEYS = frozenset(spec.rsplit(".", 1)[-1] for spec in HISTORY)
_SHIPS = "release_schema_defaults"


class NotShippable(ValueError):
    """The contract has no shipped form as it stands."""


def _parse(name: str, text: str) -> dict[str, Any]:
    try:
        data = contract_rules.parse_yaml(text)
    except yaml.YAMLError as exc:
        raise NotShippable(f"{name}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("contract"), dict):
        raise NotShippable(f"{name}: no contract header, so not a contract")
    return data


def _sites(node: Any, parts: tuple[str, ...], at: str = "") -> Iterator[tuple[Any, Any, str]]:
    """(holder, key, path) of every value a path names; `*` is each value of a mapping or a list."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in list(items):
        if parts[0] not in ("*", key):
            continue
        path = f"{at}.{key}" if at else str(key)
        if len(parts) == 1:
            yield node, key, path
        else:
            yield from _sites(value, parts[1:], path)


def _stray_history(node: Any, at: str = "") -> Iterator[str]:
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        path = f"{at}.{key}" if at else str(key)
        if key in _HISTORY_KEYS and isinstance(value, list) and value:
            yield path
        else:
            yield from _stray_history(value, path)


def _strings(node: Any, at: str = "") -> Iterator[tuple[str, str]]:
    """(path, text) of every key and every string value."""
    if isinstance(node, str):
        yield at, node
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        path = f"{at}.{key}" if at else str(key)
        if isinstance(key, str):
            yield path, key
        yield from _strings(value, path)


def _deployed(active: ProjectPaths) -> re.Pattern[str]:
    """Any name of the frozen identifier families, the one list of what this deployment's resources are called."""
    try:
        listed = contract_rules.parse_yaml(contract("public-identity.yaml", active).read_text(encoding="utf-8"))
        names = [n for row in listed["frozen_identifiers"]["families"] for n in row["family"].split(", ")]
    except (yaml.YAMLError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise NotShippable(f"public-identity.yaml: frozen_identifiers.families cannot be read ({exc!r})") from exc
    open_ended = [re.escape(n.rstrip("*")) + r"[\w/-]*" for n in names if n.endswith(("*", "/"))]
    exact = [re.escape(n) + r"(?![\w-])" for n in names if not n.endswith(("*", "/"))]
    return re.compile(r"(?<![\w-])(?:" + "|".join(open_ended + exact) + ")")


def _code_ships(name: str, table: release_table.Table) -> bool:
    """Whether a path or a dotted name (a package, a module or an attribute of one) is classified as shipping."""
    parts = name.split(".")
    stems = [name] if "/" in name else ["/".join(parts[:n]) for n in range(len(parts), 1, -1)]
    path = name if "/" in name else f"{stems[0]}.py"
    for stem in stems:
        if f"{stem}.py" in table.files or f"{stem}/" in table.directories:
            path = f"{stem}.py" if f"{stem}.py" in table.files else f"{stem}/__init__.py"
            break
    row = table.resolve(path)
    return row is not None and row.kind == "bucket" and row.bucket != "repository_only"


def _own_check(name: str, table: release_table.Table) -> bool:
    """Whether a bare word is the name of a registered check whose module does not ship."""
    entry = registry._ALL_ENTRIES.get(name)
    return entry is not None and not _code_ships(entry.module, table)


def _code_pattern(project_root: Path) -> re.Pattern[str]:
    """A path or dotted name of repository code: the declared source roots, beside the wrappers and the tests."""
    try:
        roots = [r.directory for r in require_source_roots(project_root)]
    except SourceRootsError as exc:
        raise NotShippable(f"code names cannot be judged: {exc}") from exc
    paths = "|".join(map(re.escape, ("bin", *roots, "tests")))
    dotted = "|".join(map(re.escape, (*(d for d in roots if "/" not in d), "tests")))
    return re.compile(rf"(?<![\w./-])(?:(?:{paths})/[\w./-]*\w|(?:{dotted})(?:\.[a-z_]\w*)+)")


def own_names(text: str, table: release_table.Table, paths: ProjectPaths | None = None) -> list[str]:
    """Each place a shipped form still names something only this repository has, code that does not ship included."""
    active = paths if paths is not None else current()
    names = (*_OWN_NAMES, ("a deployed resource", _deployed(active)))
    code = _code_pattern(active.project_root)
    out = []
    for path, raw in _strings(yaml.safe_load(text)):
        value = " ".join(raw.split())
        out += [f"{path} names {what} ({hit})" for what, pattern in names for hit in pattern.findall(value)]
        out += [f"{path} names code that does not ship ({n})" for n in code.findall(value) if not _code_ships(n, table)]
        out += [f"{path} names a check that does not ship ({n})" for n in _WORD.findall(value) if _own_check(n, table)]
    return out


def shipped_form(name: str, text: str) -> str:
    data = _parse(name, text)
    own = [path for spec in OWN_BLOCKS.get(name, ()) for _h, _k, path in _sites(data, tuple(spec.split(".")))]
    if own:
        raise NotShippable(f"{name}: holds this repository's own block at {own[0]} ({len(own)} in all)")
    for spec in HISTORY:
        for holder, key, path in _sites(data, tuple(spec.split("."))):
            if not isinstance(holder[key], list):
                raise NotShippable(f"{name}: {path} is not a list")
            holder[key] = []
    for spec, value in OWN_VALUES.items():
        if (name, spec) in KEPT:
            continue
        for holder, key, _path in _sites(data, tuple(spec.split("."))):
            if value is None:
                del holder[key]
            else:
                holder[key] = value
    for path in _stray_history(data):
        raise NotShippable(f"{name}: change history at {path}, which HISTORY does not name")
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def _ships(row: release_table.Row | None) -> bool:
    return row is not None and row.kind == "bucket" and row.bucket == _SHIPS


def _shipped(name: str, active: ProjectPaths, table: release_table.Table) -> str:
    row = table.resolve(contract_rel(name))
    if not _ships(row):
        raise NotShippable(release_table.describe(contract_rel(name), row) + ": only a release_schema_defaults contract ships")
    form = shipped_form(name, contract(name, active).read_text(encoding="utf-8"))
    named = own_names(form, table, active)
    if named:
        raise NotShippable(f"{name}: " + "; ".join(named))
    return form


def shipped_contract(name: str, paths: ProjectPaths | None = None) -> str:
    """Read with contract(), not contract_schema(): a build ships the tree it builds, not the installed package's copy."""
    active = paths if paths is not None else current()
    return _shipped(name, active, release_table.load(active.project_root / release_table.CONTRACT_REL))


def unshippable(table: release_table.Table, listed: Iterable[str], paths: ProjectPaths | None = None) -> list[str]:
    """Why each contract classified as shipping cannot. Persona templates are copied as they stand, so they are not asked."""
    active = paths if paths is not None else current()
    out = []
    for path in listed:
        folder, _, name = path.rpartition("/")
        if folder == CONTRACTS_REL and name.endswith(".yaml") and _ships(table.resolve(path)):
            try:
                _shipped(name, active, table)
            except NotShippable as exc:
                out.append(str(exc))
            except (OSError, UnicodeDecodeError) as exc:
                out.append(f"{name}: {exc}")
    return out
