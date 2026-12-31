"""One reading of a check-manifest Entry's tier fields, shared by the tier-demotion gate and the Class D evaluator.

Pure AST over text: nothing here imports, executes or evaluates manifest or _schema source, nothing raises, and
the only first-party import is scripts.paths. A `pre_globs` value is read as None, a tuple of string literals and
`Splat` references (starred names of single-binding all-string tuples in scripts/checks/_schema.py), or an
`Unresolvable` value. resolve() also turns a literal that names a path role into that role's path, through the
caller's registry.expander() over one tree's role tables; the form is the registry's. A name counts as bound wherever
it is bound in the file, at any depth, so a shadow or a rebinding anywhere unproves it.

A manifest is data: it holds a docstring, its imports from scripts.checks._schema and one ENTRIES tuple of Entry calls
(manifest_shape_violations), and a file that can run anything else proves no splat. The proof covers the manifest's own
text only. Code elsewhere that rewrites _schema, Entry or the loaded entries shows in the runtime comparison of
tests/checks/test__manifest_globs.py.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass, field

from scripts.paths.roles import PathRoleError

_SCHEMA_MODULE = "scripts.checks._schema"
_CHECKS_PACKAGE = "scripts.checks"
_SCHEMA_ATTR = "_schema"
_ENTRY = "Entry"
_ENTRIES = "ENTRIES"
_DATA_NODES: tuple[type[ast.AST], ...] = (
    ast.Module,
    ast.Expr,
    ast.ImportFrom,
    ast.alias,
    ast.Assign,
    ast.AnnAssign,
    ast.Name,
    ast.Attribute,
    ast.Constant,
    ast.Tuple,
    ast.Starred,
    ast.Call,
    ast.keyword,
    ast.expr_context,
)


@dataclass(frozen=True)
class Splat:
    name: str


@dataclass(frozen=True)
class Unresolvable:
    reason: str


View = tuple[str | Splat, ...] | Unresolvable | None


@dataclass(frozen=True)
class Bindings:
    names: frozenset[str] = field(default_factory=frozenset)
    modules: frozenset[str] = field(default_factory=frozenset)


def parse_module(text: str) -> ast.Module:
    """Parse `text`; an unparseable source reads as an empty module (nothing resolves, nothing is found)."""
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return ast.Module(body=[], type_ignores=[])


def _binding_counts(tree: ast.Module) -> tuple[dict[str, int], bool]:
    """Count every binding of every name in the file; the flag is True when a star import exists."""
    counts: dict[str, int] = {}
    star = False

    def bump(name: str | None) -> None:
        if name:
            counts[name] = counts.get(name, 0) + 1

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bump(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    star = True
                elif isinstance(node, ast.Import):
                    bump(alias.asname or alias.name.split(".")[0])
                else:
                    bump(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bump(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                bump(name)
        elif isinstance(node, ast.arg):
            bump(node.arg)
        elif isinstance(node, ast.ExceptHandler):
            bump(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)):
            bump(node.name)
        elif isinstance(node, ast.MatchMapping):
            bump(node.rest)
    return counts, star


def _is_string_tuple(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Tuple) and all(
        isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in node.elts
    )


def schema_glob_tuples(text: str) -> dict[str, tuple[str, ...]]:
    """Names of `_schema` text whose only binding is one module-level assignment of a tuple of string literals."""
    tree = parse_module(text)
    counts, star = _binding_counts(tree)
    if star:
        return {}
    tuples: dict[str, tuple[str, ...]] = {}
    for node in tree.body:
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and counts.get(target.id) == 1 and _is_string_tuple(value):
            elts = value.elts if isinstance(value, ast.Tuple) else []
            tuples[target.id] = tuple(str(elt.value) for elt in elts if isinstance(elt, ast.Constant))
    return tuples


def _is_data_import(node: ast.ImportFrom) -> bool:
    if node.level or any(alias.asname or alias.name == "*" for alias in node.names):
        return False
    if node.module == _CHECKS_PACKAGE:
        return all(alias.name == _SCHEMA_ATTR for alias in node.names)
    return node.module in ("__future__", _SCHEMA_MODULE)


def _is_entry_func(func: ast.expr) -> bool:
    if isinstance(func, ast.Attribute):
        return func.attr == _ENTRY and isinstance(func.value, ast.Name) and func.value.id == _SCHEMA_ATTR
    return isinstance(func, ast.Name) and func.id == _ENTRY


def _is_data_statement(node: ast.stmt) -> bool:
    if isinstance(node, ast.ImportFrom):
        return _is_data_import(node)
    if isinstance(node, ast.Expr):
        return isinstance(node.value, ast.Constant)
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    return bool(targets) and all(isinstance(target, ast.Name) for target in targets)


def _code_in(tree: ast.Module) -> list[str]:
    """One message per place where a manifest could do more than import from _schema and name values."""
    annotated = {id(node) for stmt in tree.body if isinstance(stmt, ast.AnnAssign) for node in ast.walk(stmt.annotation)}
    found = {stmt.lineno for stmt in tree.body if not _is_data_statement(stmt)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            data = _is_entry_func(node.func)
        else:
            data = isinstance(node, _DATA_NODES) or (isinstance(node, ast.Subscript) and id(node) in annotated)
        if not data:
            found.add(getattr(node, "lineno", 1))
    return [f"line {line}: code beyond the _schema imports and Entry calls" for line in sorted(found)]


def manifest_shape_violations(tree: ast.Module) -> list[str]:
    """One message per breach of the manifest shape: no other code, and one ENTRIES tuple that holds every Entry call."""
    messages = _code_in(tree)
    assigned = [node for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))]
    value = assigned[0].value if len(assigned) == 1 else None
    if _binding_counts(tree)[0].get(_ENTRIES) != 1 or not isinstance(value, ast.Tuple):
        return [*messages, f"the one assignment is not a single {_ENTRIES} tuple"]
    if {id(elt) for elt in value.elts} != {id(node) for node in ast.walk(tree) if isinstance(node, ast.Call)}:
        messages.append(f"{_ENTRIES} and the Entry calls of the file are not the same set")
    return messages


def schema_bindings(tree: ast.Module) -> Bindings:
    """The splat sources a manifest proves: unaliased top-level imports from scripts.checks._schema in a file without code."""
    counts, star = _binding_counts(tree)
    if star or _code_in(tree):
        return Bindings()
    names: set[str] = set()
    modules: set[str] = set()
    for node in tree.body:
        if not (isinstance(node, ast.ImportFrom) and node.level == 0):
            continue
        for alias in node.names:
            if alias.asname is not None or alias.name == "*" or counts.get(alias.name) != 1:
                continue
            if node.module == _SCHEMA_MODULE:
                names.add(alias.name)
            elif node.module == _CHECKS_PACKAGE and alias.name == _SCHEMA_ATTR:
                modules.add(alias.name)
    return Bindings(frozenset(names), frozenset(modules))


def _splat_name(node: ast.expr, bindings: Bindings) -> str | None:
    if not isinstance(node, ast.Starred):
        return None
    inner = node.value
    if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Load) and inner.id in bindings.names:
        return inner.id
    if isinstance(inner, ast.Attribute) and isinstance(inner.value, ast.Name) and inner.value.id in bindings.modules:
        return inner.attr
    return None


def pre_globs_view(value: ast.expr | None, bindings: Bindings) -> View:
    if value is None or (isinstance(value, ast.Constant) and value.value is None):
        return None
    if not isinstance(value, ast.Tuple):
        return Unresolvable(f"pre_globs is not a tuple literal ({type(value).__name__})")
    elements: list[str | Splat] = []
    for elt in value.elts:
        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
            elements.append(elt.value)
            continue
        splat = _splat_name(elt, bindings)
        if splat is None:
            return Unresolvable(f"pre_globs element is neither a string literal nor a proven splat ({type(elt).__name__})")
        elements.append(Splat(splat))
    return tuple(elements)


def no_roles(glob: str) -> str:
    """The reading of a caller that gives none: a string with a colon is no plain path pattern, so it is refused."""
    if ":" in glob:
        raise PathRoleError(f"no role table for {glob!r}")
    return glob


def resolve(
    view: View, tuples: dict[str, tuple[str, ...]], to_glob: Callable[[str], str] = no_roles
) -> tuple[str, ...] | Unresolvable | None:
    if view is None or isinstance(view, Unresolvable):
        return view
    resolved: list[str] = []
    for element in view:
        if isinstance(element, Splat):
            if element.name not in tuples:
                return Unresolvable(f"splat of unknown _schema tuple {element.name}")
            resolved.extend(tuples[element.name])
        else:
            resolved.append(element)
    try:
        return tuple(map(to_glob, resolved))
    except PathRoleError as exc:
        return Unresolvable(str(exc))


def _kwargs(call: ast.Call) -> dict[str, ast.expr]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg}


def _is_str(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_bool(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, bool)


def tier_field_violations(
    call: ast.Call, bindings: Bindings, tuples: dict[str, tuple[str, ...]], to_glob: Callable[[str], str] = no_roles
) -> list[str]:
    """One message per breach of the tier-field rule for an Entry call; the one definition both consumers use."""
    messages: list[str] = []
    if call.args:
        messages.append("positional argument (every field is a keyword)")
    if any(kw.arg is None for kw in call.keywords):
        messages.append("`**` keyword (fields are written out)")
    kwargs = _kwargs(call)
    if not _is_str(kwargs.get("name")):
        messages.append("`name=` is not a string literal")
    if "full_segment" in kwargs:
        node = kwargs["full_segment"]
        if not (_is_str(node) or (isinstance(node, ast.Constant) and node.value is None)):
            messages.append("`full_segment=` is not a string literal or None")
    for tier_field in ("pre", "product_coupled"):
        if tier_field in kwargs and not _is_bool(kwargs[tier_field]):
            messages.append(f"`{tier_field}=` is not a bool literal")
    view = pre_globs_view(kwargs.get("pre_globs"), bindings)
    resolved = resolve(view, tuples, to_glob)
    if isinstance(resolved, Unresolvable):
        messages.append(f"`pre_globs=` is unresolvable: {resolved.reason}")
    return messages
