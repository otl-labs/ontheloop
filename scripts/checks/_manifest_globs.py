"""One reading of a check-manifest Entry's tier fields, shared by the tier-demotion gate and the Class D evaluator.

Pure AST over text: nothing here imports, executes or evaluates manifest or _schema source, nothing raises, and
no first-party module is imported. A `pre_globs` value is read as None, a tuple of string literals and
`Splat` references (starred names of single-binding all-string tuples in scripts/checks/_schema.py), or an
`Unresolvable` value. A name counts as bound wherever it is bound in the file, at any depth, so a shadow
or a rebinding anywhere unproves it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

_SCHEMA_MODULE = "scripts.checks._schema"
_CHECKS_PACKAGE = "scripts.checks"
_SCHEMA_ATTR = "_schema"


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


def schema_bindings(tree: ast.Module) -> Bindings:
    """The splat sources a manifest proves: unaliased top-level imports from scripts.checks._schema."""
    counts, star = _binding_counts(tree)
    if star:
        return Bindings()
    names: set[str] = set()
    modules: set[str] = set()
    stored_bases = {
        node.value.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)) and isinstance(node.value, ast.Name)
    }
    for node in tree.body:
        if not (isinstance(node, ast.ImportFrom) and node.level == 0):
            continue
        for alias in node.names:
            if alias.asname is not None or alias.name == "*" or counts.get(alias.name) != 1:
                continue
            if node.module == _SCHEMA_MODULE:
                names.add(alias.name)
            elif node.module == _CHECKS_PACKAGE and alias.name == _SCHEMA_ATTR and alias.name not in stored_bases:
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


def resolve(view: View, tuples: dict[str, tuple[str, ...]]) -> tuple[str, ...] | Unresolvable | None:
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
    return tuple(resolved)


def _kwargs(call: ast.Call) -> dict[str, ast.expr]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg}


def _is_str(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_bool(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, bool)


def tier_field_violations(call: ast.Call, bindings: Bindings, tuples: dict[str, tuple[str, ...]]) -> list[str]:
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
    resolved = resolve(view, tuples)
    if isinstance(resolved, Unresolvable):
        messages.append(f"`pre_globs=` is unresolvable: {resolved.reason}")
    return messages
