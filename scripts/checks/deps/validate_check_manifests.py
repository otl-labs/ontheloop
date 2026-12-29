"""Class D evaluator for docs/contracts/check-manifest.yaml (Decision 168/169).

Asserts, by AST over every domain manifest (scripts/checks/*/_manifest.py), that every
Entry.module is a plain ast.Constant str (never an f-string, a computed constant, or a
"module:attr" colon form) that resolves to a real scripts.dependency_graph node; that an attr, which an
Entry may leave out, is a plain ast.Constant str equal to the Entry's name; and that
scripts.checks._schema.SEGMENT_TOKENS equals
check-manifest.yaml's declared_segment_tokens (derive-and-assert, so contract and dataclass
cannot drift with both gates green). It also asserts the tier-field rule (scripts/checks/_manifest_globs.py): every
Entry's name, pre, product_coupled, full_segment and pre_globs are literals or proven _schema splats, with no
positional or `**` arguments and no marker escape, and that a manifest is data: a docstring, its _schema imports and one
ENTRIES tuple of Entry calls (manifest_shape_violations). Last, the placement rules: each Entry sits in the manifest of the
package that holds its module, no name repeats, no other file under scripts/checks/ builds an Entry, and the contract's
`domains` names exactly the packages that have a manifest.
"""

from __future__ import annotations

import ast
from collections.abc import Container, Iterable
from pathlib import Path, PurePosixPath

import yaml

from scripts.checks import _common, _manifest_globs, registry
from scripts.checks._schema import SEGMENT_TOKENS
from scripts.paths import contract_rel
from scripts.paths.at_ref import tree_reader, tree_rel
from scripts.paths.roots import files

_MANIFEST_GLOB = "scripts/checks/*/_manifest.py"
_SCHEMA_REL = "scripts/checks/_schema.py"
_UNNAMED = "<unnamed>"
# The modules under scripts/checks/ that hold the Entry class, by their last name
_ENTRY_HOLDERS = frozenset({"_schema", "registry", "_manifest"})


def _entry_calls(nodes: Iterable[ast.AST]) -> list[ast.Call]:
    calls: list[ast.Call] = []
    for node in nodes:
        if isinstance(node, ast.Call):
            func = node.func
            if (isinstance(func, ast.Name) and func.id == "Entry") or (
                isinstance(func, ast.Attribute) and func.attr == "Entry"
            ):
                calls.append(node)
    return calls


def _kwarg_value(call: ast.Call, name: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _entry_display_name(call: ast.Call) -> str:
    node = _kwarg_value(call, "name")
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return _UNNAMED


def _callable_field_violations(call: ast.Call, entry_name: str, graph: Container[str]) -> list[str]:
    """What is wrong with the module/attr pair that names the check's function; `name=` itself is a tier-field rule."""
    found: list[str] = []
    for field in ("module", "attr"):
        value_node = _kwarg_value(call, field)
        if value_node is None:
            if field == "module":
                found.append(" is missing `module=`.")
            continue
        if not (isinstance(value_node, ast.Constant) and isinstance(value_node.value, str)):
            found.append(
                f"'s `{field}=` is not a bare string-literal constant (f-string, computed value, or non-string constant)."
            )
        elif field == "attr" and value_node.value != entry_name:
            found.append(
                f"'s attr={value_node.value!r} is not its name -- a check's name is its function's name, so leave `attr=` out."
            )
        elif field == "module" and ":" in value_node.value:
            found.append(
                f"'s module={value_node.value!r} uses a colon 'module:attr' form -- name and module are two separate fields."
            )
        elif field == "module" and value_node.value not in graph:
            found.append(f"'s module={value_node.value!r} does not resolve to a real scripts.dependency_graph node.")
    return found


def _placement_violations(call: ast.Call, entry_name: str, package: str, homes: dict[str, str]) -> list[str]:
    """An Entry outside its module's own package, or a second Entry of one name; `homes` collects each name's package."""
    found: list[str] = []
    module = _kwarg_value(call, "module")
    if isinstance(module, ast.Constant) and isinstance(module.value, str):
        if ":" not in module.value and not module.value.startswith(f"scripts.checks.{package}."):
            found.append(f"'s module={module.value!r} is not in this manifest's own package, scripts/checks/{package}/.")
    if entry_name != _UNNAMED:
        if entry_name in homes:
            found.append(f" is also declared in scripts/checks/{homes[entry_name]}/_manifest.py.")
        homes.setdefault(entry_name, package)
    return found


def _entry_bindings(nodes: list[ast.AST]) -> tuple[set[str], set[str], bool]:
    """How a file reaches Entry: the bare names bound to it, the module expressions that hold it, and whether it is renamed."""
    names: set[str] = set()
    modules: set[str] = set()
    renamed = False
    for node in nodes:
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name.rsplit(".", 1)[-1] in _ENTRY_HOLDERS)
        if not isinstance(node, ast.ImportFrom) or not (node.level or (node.module or "").startswith("scripts.checks")):
            continue
        holds_entry = (node.module or "").rsplit(".", 1)[-1] in _ENTRY_HOLDERS
        for alias in node.names:
            if holds_entry and alias.name in ("Entry", "*"):
                names.add(alias.asname or "Entry")
                renamed = renamed or alias.asname not in (None, "Entry")
            elif alias.name in _ENTRY_HOLDERS:
                modules.add(alias.asname or alias.name)
    return names, modules, renamed


def _stray_entry_violations(manifest_paths: list[Path]) -> list[str]:
    """Files under scripts/checks/ that build an Entry where no reader of the manifests would look for it."""
    found: list[str] = []
    for path in sorted(set((_common.ROOT / "scripts" / "checks").rglob("*.py")) - set(manifest_paths)):
        source = path.read_text(encoding="utf-8", errors="replace")
        if "Entry" not in source or not any(holder in source for holder in _ENTRY_HOLDERS):
            continue
        nodes = list(ast.walk(_manifest_globs.parse_module(source)))
        names, modules, renamed = _entry_bindings(nodes)

        def is_entry(node: ast.AST) -> bool:
            if isinstance(node, ast.Name):
                return node.id in names
            return isinstance(node, ast.Attribute) and node.attr == "Entry" and ast.unparse(node.value) in modules

        rel = path.relative_to(_common.ROOT).as_posix()
        if renamed or any(
            isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value and is_entry(node.value) for node in nodes
        ):
            found.append(f"{rel}: imports Entry under another name, which hides its entries from every reader.")
        elif any(isinstance(node, ast.Call) and is_entry(node.func) for node in nodes):
            found.append(f"{rel}: builds an Entry outside {_MANIFEST_GLOB}, where no reader of the manifests finds it.")
    return found


def _domain_table_violations(contract: dict[str, object], packages: set[str]) -> list[str]:
    declared = contract.get("domains")
    if not isinstance(declared, dict) or not all(isinstance(text, str) and text.strip() for text in declared.values()):
        return ["check-manifest.yaml needs a `domains` table that gives every check domain a subject."]
    if set(declared) != packages:
        differ = sorted(set(declared) ^ packages, key=str)
        return [f"check-manifest.yaml's `domains` and the packages with a manifest differ: {differ}."]
    return []


def _head_schema_tuples() -> dict[str, tuple[str, ...]]:
    try:
        return _manifest_globs.schema_glob_tuples((_common.ROOT / _SCHEMA_REL).read_text(encoding="utf-8"))
    except OSError:
        return {}


@registry.register("validate_check_manifests", owner="platform")
def validate_check_manifests(failed: list[str]) -> None:
    print("\n=== Check-manifest grammar (Decision 168/169, docs/contracts/check-manifest.yaml) ===")
    error_count_before = len(failed)

    # Genuine runtime use (read below), not merely an assignment -- this is what makes this
    # module's {check: validate_check_manifests} evaluator declaration in check-manifest.yaml
    # resolve (executable-context basename match, not a docstring mention). Computed HERE (not a
    # module-level constant) so a patched _common.ROOT is honoured on every call, not just the
    # module's own import time.
    contract_path = _common.ROOT / contract_rel("check-manifest.yaml")

    manifest_paths = sorted(_common.ROOT.glob(_MANIFEST_GLOB))
    if not manifest_paths:
        failed.append("Check-manifest grammar: no scripts/checks/*/_manifest.py files found.")
        return

    # Deferred import: scripts.dependency_graph imports networkx at module scope, and this is the
    # sole place it is used here -- the same pattern validate_import_contracts/
    # validate_dependency_graph_freshness already use.
    from scripts.dependency_graph import build_graph  # noqa: PLC0415

    graph = build_graph(repo_root=_common.ROOT)
    schema_tuples = _head_schema_tuples()
    instance_rel = PurePosixPath(files().project_file).parent.as_posix()
    to_glob = registry.expander(tree_rel(tree_reader(_common.ROOT), instance_rel, "head"))
    entries_examined = 0
    homes: dict[str, str] = {}

    for path in manifest_paths:
        rel = path.relative_to(_common.ROOT).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError) as exc:
            failed.append(f"Check-manifest grammar: {rel}: {exc}")
            continue

        for message in _manifest_globs.manifest_shape_violations(tree):
            failed.append(f"Check-manifest grammar: {rel}: {message}.")
        bindings = _manifest_globs.schema_bindings(tree)
        for call in _entry_calls(ast.walk(tree)):
            entries_examined += 1
            entry_name = _entry_display_name(call)
            for message in _manifest_globs.tier_field_violations(call, bindings, schema_tuples, to_glob):
                failed.append(f"Check-manifest grammar: {rel}: Entry {entry_name!r}: {message}.")
            for message in (
                *_callable_field_violations(call, entry_name, graph),
                *_placement_violations(call, entry_name, path.parent.name, homes),
            ):
                failed.append(f"Check-manifest grammar: {rel}: Entry {entry_name!r}{message}")
    registry.examined(entries_examined, unit="manifest_entries")
    failed.extend(f"Check-manifest grammar: {message}" for message in _stray_entry_violations(manifest_paths))

    try:
        contract_data = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        failed.append(f"Check-manifest grammar: {contract_path}: {exc}")
        contract_data = None

    if isinstance(contract_data, dict):
        packages = {path.parent.name for path in manifest_paths}
        failed.extend(f"Check-manifest grammar: {message}" for message in _domain_table_violations(contract_data, packages))
        declared = contract_data.get("entry_grammar", {}).get("declared_segment_tokens")
        declared_set = set(declared) if isinstance(declared, list) else None
        if declared_set is None:
            failed.append("Check-manifest grammar: check-manifest.yaml is missing entry_grammar.declared_segment_tokens.")
        elif declared_set != SEGMENT_TOKENS:
            failed.append(
                "Check-manifest grammar: scripts.checks._schema.SEGMENT_TOKENS != check-manifest.yaml's "
                f"declared_segment_tokens (symmetric difference: {sorted(declared_set ^ SEGMENT_TOKENS)})."
            )
    else:
        failed.append(f"Check-manifest grammar: {contract_path} did not parse to a YAML mapping.")

    new_failures = len(failed) - error_count_before
    if new_failures == 0:
        print(f"  PASS: {len(manifest_paths)} manifest(s) scanned.")
    else:
        print(f"  FAIL: {new_failures} violation(s).")
