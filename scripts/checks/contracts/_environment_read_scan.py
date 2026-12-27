"""The environment names a Python module reads, for validate_environment_reads (rec-6725; Decision 224 cl.6).

The environment is os.environ, a copy of it, a local or parameter default bound to either, or any name or attribute called
env or environ. Every use of it is one of: a read (get, setdefault, a pop whose value is used, a subscript load, an in test,
os.getenv), a write, a copy, a binding, a return, or a hand-over to a parameter called env or environ. Any other use of
os.environ or of a name bound to it is a computed read, and so is a loop over any environment, so a form not listed here
fails instead of passing. Bindings are followed until no new alias appears, so an alias of an alias counts whatever order the
module binds them in. A read's key resolves from a literal, or from a string constant its module, or the scanned module it is
imported from, binds once; one that does not resolve is a computed read of its enclosing function. On a mapping that is only
named env, a key that is no variable name is no read, unless the mapping's get was first bound to a name. Not seen: an
environment a function returns, a parameter called env passes on, or another module binds under a name of its own, that is
then read under another name; a constant another module rebinds by attribute; os under a second name that is not an import's;
reflection (getattr, vars, a renamed os attribute); os.environb and os.getenvb; a third-party library's reads.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

_MAPPING_NAME = re.compile(r"^_?env(iron)?$")
_VARIABLE = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_MENTION = re.compile(r"environ|getenv|\b_?env\b")
_LOOKUPS = frozenset({"get", "setdefault", "pop"})
_VIEWS = frozenset({"items", "keys", "values"})
_QUIET = frozenset({"update", "copy", "clear"})
_LOAD = ast.Load()
_Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class ModuleReads:
    names: dict[str, int] = field(default_factory=dict)
    computed: dict[str, set[ast.expr]] = field(default_factory=dict)


def module_name(rel: str) -> str:
    return rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _parse(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _targets(node: ast.AST) -> tuple[list[ast.expr], ast.expr | None]:
    if isinstance(node, ast.Assign):
        return node.targets, node.value
    return ([node.target], node.value) if isinstance(node, (ast.AnnAssign, ast.NamedExpr)) else ([], None)


def _rebound(tree: ast.Module) -> set[str]:
    """The names a module binds more than once in its own scope, or that a function of it declares global."""
    bound = Counter[str]()
    todo: list[ast.AST] = [*tree.body]
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound[node.id] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update(alias.asname or alias.name for alias in node.names)
        if not isinstance(node, (_Function, ast.Lambda, ast.ClassDef)):
            todo.extend(ast.iter_child_nodes(node))
    declared = {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}
    return declared | {name for name, n in bound.items() if n > 1}


def string_constants(tree: ast.Module) -> dict[str, str]:
    """The names a module binds once, at its top level, to a string."""
    out: dict[str, str] = {}
    for node in tree.body:
        targets, value = _targets(node)
        for target in targets:
            pairs = [(target, value)]
            if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
                pairs = list(zip(target.elts, value.elts, strict=False))
            for name, item in pairs:
                if isinstance(name, ast.Name) and isinstance(item, ast.Constant) and isinstance(item.value, str):
                    out[name.id] = item.value
    rebound = _rebound(tree) if out else set[str]()
    return {name: value for name, value in out.items() if name not in rebound}


def _named(node: ast.AST) -> bool:
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    return bool(_MAPPING_NAME.match(name))


def _defaults(node: ast.arguments) -> Iterator[tuple[str, ast.expr]]:
    positional = [*node.posonlyargs, *node.args]
    yield from ((a.arg, d) for a, d in zip(reversed(positional), reversed(node.defaults), strict=False))
    yield from ((a.arg, d) for a, d in zip(node.kwonlyargs, node.kw_defaults, strict=True) if d is not None)


class Sources:
    """The scanned modules: string constants by module, and the positional parameter names of each module's functions."""

    def __init__(self, sources: Mapping[str, str]) -> None:
        self._texts = {module_name(rel): text for rel, text in sources.items()}
        self._constants: dict[str, dict[str, str]] = {}
        self.trees = {rel: _parse(text) for rel, text in sources.items() if _MENTION.search(text)}
        self.parameters: dict[tuple[str, str], list[list[str]]] = {}
        for rel, tree in self.trees.items():
            for node in ast.walk(tree) if tree is not None else ():
                if isinstance(node, _Function):
                    names = [a.arg for a in [*node.args.posonlyargs, *node.args.args] if a.arg not in ("self", "cls")]
                    self.parameters.setdefault((module_name(rel), node.name), []).append(names)

    def constants(self, module: str) -> dict[str, str]:
        if module not in self._constants:
            tree = _parse(self._texts.get(module, ""))
            self._constants[module] = string_constants(tree) if tree is not None else {}
        return self._constants[module]

    def takes_env(self, module: str, name: str, index: int) -> bool:
        """Every function of that name in the module takes a parameter called env at index; an unresolved callee has none."""
        found = self.parameters.get((module, name), [])
        return bool(found) and all(index < len(names) and _MAPPING_NAME.match(names[index]) for names in found)


class _Reader:
    def __init__(self, module: str, tree: ast.Module, sources: Sources) -> None:
        self.found, self.sources, self.local = ModuleReads(), sources, string_constants(tree)
        self.module, self.modules = module, dict[str, str]()
        self.imported_names = set[str]()
        self.os_names, self.getenv_names = {"os"}, set[str]()
        self.parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        nodes = [tree, *self.parents]
        imported = {name for node in nodes for name in self._import(node)}
        self.bound: dict[ast.AST, set[str]] = {tree: imported}
        self.stored = self._stored(nodes)
        self.rebound = {name for node in nodes if isinstance(node, ast.Global) for name in node.names}
        known = -1
        while known != (known := len(self.getenv_names) + sum(map(len, self.bound.values()))):
            for node in nodes:
                self._bind(node)
        for node in nodes:
            self._visit(node)

    def _import(self, node: ast.AST) -> Iterator[str]:
        if isinstance(node, ast.Import):
            for alias in node.names:
                self.modules[alias.asname or alias.name] = alias.name
                if alias.name == "os" and alias.asname:
                    self.os_names.add(alias.asname)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                name = alias.asname or alias.name
                if node.module == "os" and alias.name == "environ":
                    yield name
                elif node.module == "os" and alias.name == "getenv":
                    self.getenv_names.add(name)
                elif (value := self.sources.constants(node.module).get(alias.name)) is not None:
                    self.local.setdefault(name, value)
                    self.imported_names.add(name)
                else:
                    self.modules[name] = f"{node.module}.{alias.name}"

    def _bind(self, node: ast.AST) -> None:
        targets, value = _targets(node)
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        if value is not None and self._getter(value):
            self.getenv_names.update(names)
        elif value is not None and self._whole(value):
            self.bound.setdefault(self._scope(node), set()).update(names)
        elif isinstance(value, ast.Attribute) and value.attr == "get" and (self._whole(value.value) or _named(value.value)):
            self.getenv_names.update(names)
        elif isinstance(node, ast.arguments):
            taken = {name for name, default in _defaults(node) if self._whole(default)}
            self.bound.setdefault(self.parents[node], set()).update(taken)
            self.getenv_names.update(name for name, default in _defaults(node) if self._getter(default))

    def _stored(self, nodes: list[ast.AST]) -> dict[ast.AST, list[str]]:
        """The names each scope binds itself: its parameters and every assignment in it."""
        out: dict[ast.AST, list[str]] = {}
        for node in nodes:
            if isinstance(node, ast.arg):
                out.setdefault(self.parents[self.parents[node]], []).append(node.arg)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                out.setdefault(self._scope(node), []).append(node.id)
        return out

    def _constant(self, node: ast.Name) -> str | None:
        """The module constant node names, unless a function around it, a global or another assignment rebinds the name."""
        scope = self._scope(node)
        while not isinstance(scope, ast.Module):
            if node.id in self.stored.get(scope, ()):
                return None
            scope = self._scope(self.parents[scope])
        own = 0 if node.id in self.imported_names else 1
        rebound = node.id in self.rebound or self.stored.get(scope, []).count(node.id) > own
        return None if rebound else self.local.get(node.id)

    def _getter(self, node: ast.AST) -> bool:
        """os.getenv, or a name already bound to it or to an environment's get."""
        if isinstance(node, ast.NamedExpr):
            return self._getter(node.value)
        return self._os_attr(node, "getenv") or (isinstance(node, ast.Name) and node.id in self.getenv_names)

    def _getter_kept(self, node: ast.AST) -> bool:
        """True when a getter is called, or kept under a plain name or as a parameter default."""
        up = self.parents[node]
        if isinstance(up, ast.arguments) or (isinstance(up, ast.Call) and up.func is node):
            return True
        targets, value = _targets(up)
        return value is node and all(isinstance(t, ast.Name) for t in targets)

    def _scope(self, node: ast.AST) -> ast.AST:
        while not isinstance(node, (_Function, ast.Lambda, ast.Module)):
            node = self.parents[node]
        return node

    def _site(self, node: ast.AST) -> str:
        names = []
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, (_Function, ast.ClassDef)):
                names.append(node.name)
        return ".".join(reversed(names)) or "<module>"

    def _os_attr(self, node: ast.AST, attr: str) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == attr
            and isinstance(node.value, ast.Name)
            and node.value.id in self.os_names
        )

    def _real(self, node: ast.AST) -> bool:
        if not isinstance(node, ast.Name):
            return self._os_attr(node, "environ")
        scope: ast.AST | None = self._scope(node)
        while scope is not None:
            if node.id in self.bound.get(scope, ()):
                return True
            scope = self._scope(self.parents[scope]) if scope in self.parents else None
        return False

    def _whole(self, node: ast.expr) -> bool:
        """The environment itself, a copy of it, or an expression that yields one."""
        if isinstance(node, ast.Call):
            copied = isinstance(node.func, ast.Name) and node.func.id == "dict" and len(node.args) == 1
            taken = isinstance(node.func, ast.Attribute) and node.func.attr == "copy" and self._whole(node.func.value)
            return taken or (copied and self._whole(node.args[0]))
        if isinstance(node, ast.NamedExpr):
            return self._whole(node.value)
        if isinstance(node, ast.IfExp):
            return self._whole(node.body) or self._whole(node.orelse)
        if isinstance(node, ast.BoolOp):
            return any(self._whole(v) for v in node.values)
        if isinstance(node, ast.Dict):
            return any(key is None and self._whole(value) for key, value in zip(node.keys, node.values, strict=True))
        return self._real(node)

    def _key(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return self._constant(node)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return self.sources.constants(self.modules.get(node.value.id, "")).get(node.attr)
        return None

    def _record(self, real: bool, key: ast.expr | None, node: ast.expr) -> None:
        name = self._key(key) if key is not None else None
        if name is None:
            self.found.computed.setdefault(self._site(node), set()).add(node)
        elif real or _VARIABLE.match(name):
            self.found.names.setdefault(name, node.lineno)

    def _visit(self, node: ast.AST) -> None:
        if isinstance(node, ast.Call):
            func = node.func
            if self._getter(func):
                self._record(True, node.args[0] if node.args else None, node)
        if isinstance(node, (ast.Name, ast.Attribute, ast.NamedExpr)) and isinstance(getattr(node, "ctx", _LOAD), ast.Load):
            if self._getter(node) and not self._getter_kept(node):
                self._record(True, None, node)
        if isinstance(node, ast.expr) and not isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del)):
            real = self._whole(node)
            looped = real or isinstance(self._iterated(node), (ast.For, ast.AsyncFor, ast.comprehension))
            if (real or _named(node)) and not self._used(node, self.parents[node], real) and looped:
                self._record(True, None, node)

    def _iterated(self, node: ast.expr) -> ast.AST:
        """What consumes node, or node.items(), node.keys() or node.values()."""
        up = self.parents[node]
        if isinstance(up, ast.Attribute) and up.attr in _VIEWS and isinstance(self.parents[up], ast.Call):
            up = self.parents[self.parents[up]]
        return up

    def _used(self, node: ast.expr, up: ast.AST, real: bool) -> bool:
        """Record a read of the environment at node; True when its use there is a known one."""
        if isinstance(up, ast.Attribute):
            return self._method(up, self.parents[up], real)
        if isinstance(up, ast.Subscript) and up.value is node:
            if isinstance(up.ctx, ast.Load) or isinstance(self.parents[up], ast.AugAssign):
                self._record(real, up.slice, up)
            return True
        if isinstance(up, ast.Compare):
            if len(up.ops) == 1 and isinstance(up.ops[0], (ast.In, ast.NotIn)) and up.left is not node:
                self._record(real, up.left, up)
            return all(isinstance(op, (ast.In, ast.NotIn, ast.Is, ast.IsNot)) for op in up.ops)
        if isinstance(up, ast.Call):
            return node is up.func or self._whole(up) or self._handed_over(up.func, up.args.index(node))
        if isinstance(up, ast.keyword):
            return bool(up.arg and _MAPPING_NAME.match(up.arg))
        targets, value = _targets(up)
        if value is node:
            return self._kept(up, targets)
        returned = isinstance(up, ast.Return) or (isinstance(up, ast.Tuple) and isinstance(self.parents[up], ast.Return))
        if isinstance(up, ast.Dict):
            return self._whole(up) and node in up.values and up.keys[up.values.index(node)] is None
        return returned or isinstance(up, (ast.BoolOp, ast.IfExp, ast.arguments))

    def _kept(self, binding: ast.AST, targets: list[ast.expr]) -> bool:
        """True when the environment is bound where later reads of it are still seen."""
        if isinstance(self.parents[binding], ast.ClassDef) or any(getattr(t, "id", "") in self.rebound for t in targets):
            return False
        return all(isinstance(t, ast.Name) or _named(t) for t in targets)

    def _handed_over(self, function: ast.expr, index: int) -> bool:
        if isinstance(function, ast.Name):
            module, _, name = self.modules.get(function.id, f"{self.module}.{function.id}").rpartition(".")
            return self.sources.takes_env(module, name, index)
        if not isinstance(function, ast.Attribute):
            return False
        owner = function.value.id if isinstance(function.value, ast.Name) else ""
        return self.sources.takes_env(self.modules.get(owner, ""), function.attr, index)

    def _method(self, access: ast.Attribute, up: ast.AST, real: bool) -> bool:
        if not isinstance(up, ast.Call) or up.func is not access:
            targets, value = _targets(up)
            return access.attr == "get" and value is access and all(isinstance(t, ast.Name) for t in targets)
        if access.attr in _LOOKUPS:
            if access.attr != "pop" or not isinstance(self.parents[up], ast.Expr):
                self._record(real, up.args[0] if up.args else None, up)
            return True
        return access.attr in _QUIET


def scan(texts: Mapping[str, str]) -> tuple[dict[str, ModuleReads], list[str]]:
    """Reads by repository path, and a finding for each file that names the environment and does not parse."""
    sources = Sources(texts)
    findings = [
        f"{rel} names the environment and does not parse, so its reads are unknown"
        for rel, tree in sources.trees.items()
        if tree is None
    ]
    return {
        rel: _Reader(module_name(rel), tree, sources).found for rel, tree in sources.trees.items() if tree is not None
    }, findings
