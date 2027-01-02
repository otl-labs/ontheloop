"""Module-location roots in core code never rise against the base (rec-5824; release-boundary audit RB-01).

A root is an expression derived from ``__file__`` that climbs above the module's own directory: two or more hops,
where ``__file__`` is 0, each ``.parent``, ``os.path.dirname`` or ``'..'`` segment adds 1 and ``parents[n]`` adds n+1,
directly or through a name bound from such an expression in the same module. Each outermost root expression counts
once. An installed build would read project data from its own install directory through one. ontheloop.paths resolves
roots instead; its release-root accessor (the package's paths/roots.py) is the one exemption. Per changed .py file under the
core trees, HEAD's count must not exceed the base's (decision_reads_through_fixture precedent, rec-5638), so parallel
migrations shrink their own files without a shared baseline. A one-hop sibling read
(``Path(__file__).parent / 'data.yaml'``) is package data and is measured by --census, never gated.

Known blind spots: ``__file__`` passed through ``inspect.getfile``, ``sys.modules[...].__file__``, ``__spec__.origin``,
``os.pardir`` or ``Path(__file__).parts`` slicing is not traced; a root built in one module and imported by another
counts once, where it is built; a revert that restores a root reads as a rise (no marker route, Decision 187).

Second counter (rec-5564): over the diff's test files under tests/ (changed, added, deleted, renamed and untracked, so a
split or move nets out), the total of resolver ROOT patch targets at head must not exceed the same total at the base. A
target is the first positional or target= argument of a call named patch or setattr when it is a str constant, a Name
bound once at module level to one (and not rebound by an enclosing function) or an f-string of such Names with no
conversion or format spec, and it names scripts.checks[.<path>]._common.ROOT, scripts.validate.ROOT or
scripts.roadmap.plan_obligations.ROOT. Blind spot by decision (operator card 2026-12-01 10:00Z): receiver forms
(patch.object, setattr on a module object, ``X.ROOT = ...``), concatenation, .format, unevaluable f-strings,
sys.modules lookups, patch.multiple and patch.dict do not count; a file that does not parse counts 0 on that side; the
resolver's own contract test (PATCH_EXEMPT) is exempt.

Third counter (rec-5573, scripts/checks/hygiene/_repo_paths.py): repository-path literals in shipping modules, gated
unless the target ships as code, plus reads by name (a string that names a file below docs/contracts, sub-folder
included, as contract() takes it) of a contract that does not ship (rec-7289). Their sum never rises across the diff and is
zero inside the ontheloop package; the zero lock below holds the paths alone. Blind spots, owned by rec-5928: paths passed
through variables or built by f-strings or format, constants concatenated with +, a literal or a read in a message (raise,
assert, or a positional argument of a call named print, warning, error, info, debug, exception or critical; keyword
arguments count), an import name bound twice in one module, a join from a star import of os.path or through a name
assigned to it, a target reclassified without a .py change, a module reclassified to non-shipping in the same diff
dropping out of both totals, a non-code file inside a directory that also holds shipping .py (gated as a file literal,
reported as a directory join), split module rows such as scripts/validate.py never scanned, a wildcard spelling of a
single file reported as a glob, and a tracked-set-only change (a new docs file matching an existing literal) not
selecting the check under --pre, so the package and stale-row findings can first fire on the full tier.

Zero lock (rec-5941, scripts/checks/hygiene/_zero_lock.py): a directory (the parent of a core-tree .py file, non-recursive)
whose modules hold zero module-location roots (or zero gated repository paths) at the base must hold zero of that kind at
head, and so must a new subdirectory under it, so a move that nets out across the diff cannot regress a migrated package.
Each counter is locked on its own. A module that does not parse drops from its directory's totals, and the lock adds no
finding of its own: at head the per-file loop already fails it, and paths/roots.py, which that loop leaves out, is
imported by this check; at the base it is not compared, so a repair of a broken module stays mergeable. Blind spots: a
directory with no ancestor holding a .py at the base is not locked; a diff whose only file in a directory is EXEMPT does not
select that directory, since the pairs drop EXEMPT paths; a module moved into a new subpackage under any directory that was
zero at the base fails until its sites are mediated, with no marker route. Intended policy: the scripts/ root row is
repository_only, so scripts/ is gated-zero by construction and every new shipping package directly under scripts/ is
gated-locked from creation, not only migrated packages.

Fourth counter (rec-6110, scripts/checks/hygiene/_config_role_reads.py): per changed module, literal reads of roled
config files (project roles under config/, instance and release roles) and folder-role joins landing on
a file with its own role never rise against the base, both sides counted under head's role table. Blind spots: those of
_repo_paths (f-strings, + concatenation, variable indirection, messages); folder-role joins written as f-strings, with +
over role_rel, through a join _repo_paths._operands does not flatten (a chained joinpath whose receiver is itself a
join), a role result bound to a variable and then joined, .parent or .with_name navigation from a per-file role, the
role(name=...) keyword form and a role name passed as a variable; Lambda-packaged modules; a role removed in the same
diff (its readers reverted to literals count zero on both sides; test_roles_resolve_to_replaced_literals catches it on
the full tier).

Fifth counter (rec-7811, scripts/checks/hygiene/_moved_imports.py): per changed module or test, uses of the old name of a
module that moved into ontheloop never rise against the base.

A file that is there and cannot be read stops the check with one finding that names the file (rec-6024); the zero lock names
it and goes on.
"""

from __future__ import annotations

import ast
import functools
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from ontheloop.paths.roots import TABLES_REL
from scripts.checks import _common, registry
from scripts.checks.hygiene import _config_role_reads, _moved_imports, _repo_paths, _role_homes, _zero_lock

TREES = _repo_paths.TREES
GLOBS = tuple(f"{tree}/*.py" for tree in TREES)
EXEMPT = frozenset({f"{TABLES_REL}/roots.py"})
TEST_GLOB = "tests/*.py"
PATCH_EXEMPT = frozenset({"tests/checks/_common/test_project_resolver.py"})
_RESOLVER_ROOT = re.compile(r"^scripts\.checks\.(?:\w+\.)*_common\.ROOT$")
_RESOLVER_EXACT = frozenset({"scripts.validate.ROOT", "scripts.roadmap.plan_obligations.ROOT"})
_PATCH_CALLS = frozenset({"patch", "setattr"})
_PATCH_FIX = (
    "use the fixture_project fixture (tests.fixtures.project_root) or ontheloop.paths.use_project; for code that runs in "
    "threads (use_project is a ContextVar) pass root explicitly or monkeypatch.setenv OTL_PROJECT_ROOT"
)
_PASSTHROUGH = frozenset({"resolve", "absolute", "abspath", "realpath", "normpath", "expanduser"})
_PATH_CTORS = frozenset({"Path", "PurePath", "PosixPath"})
_DECOMPOSE = "when decomposing a module, keep the root in the module that had it and import it from there"


def _fix(rel: str) -> str:
    if rel.startswith(".claude/hooks/"):
        return f"read CLAUDE_PROJECT_DIR, which Claude Code sets for every hook; {_DECOMPOSE}"
    if rel.startswith(("src/", "packages/")):
        return (
            "read data shipped beside the module with importlib.resources.files(__package__), and project data "
            f"through ontheloop.paths; {_DECOMPOSE}"
        )
    return f"resolve the path through ontheloop.paths (current().project_root or a role accessor); {_DECOMPOSE}"


def _call_name(node: ast.Call) -> str:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _ups(parts: list[ast.expr]) -> int:
    total = 0
    for part in parts:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            total += sum(1 for seg in part.value.replace("\\", "/").split("/") if seg == "..")
    return total


def _hops(node: ast.AST, tainted: dict[str, int]) -> int | None:
    """Directory hops above the module file this expression climbs, or None when it is not __file__-derived."""
    if isinstance(node, ast.Name):
        return 0 if node.id == "__file__" else tainted.get(node.id)
    if isinstance(node, ast.Attribute) and node.attr == "parent":
        inner = _hops(node.value, tainted)
        return None if inner is None else inner + 1
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
        inner = _hops(node.value.value, tainted)
        index = node.slice
        step = 2
        if isinstance(index, ast.Constant) and isinstance(index.value, int) and index.value >= 0:
            step = index.value + 1
        return None if inner is None else inner + step
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        inner = _hops(node.left, tainted)
        ups = _ups([node.right])
        return inner + ups if inner is not None and ups else None
    if isinstance(node, ast.Call):
        name = _call_name(node)
        if name in _PATH_CTORS and node.args:
            return _hops(node.args[0], tainted)
        if name in _PASSTHROUGH:
            func = node.func
            target = node.args[0] if node.args else func.value if isinstance(func, ast.Attribute) else None
            return _hops(target, tainted) if target is not None else None
        if name == "dirname" and node.args:
            inner = _hops(node.args[0], tainted)
            return None if inner is None else inner + 1
        if name == "join" and node.args:
            inner = _hops(node.args[0], tainted)
            ups = _ups(list(node.args[1:]))
            return inner + ups if inner is not None and ups else None
    return None


@functools.lru_cache(maxsize=4096)
def root_sites(text: str) -> tuple[list[int], list[int]]:
    """(lines of each outermost counted root, lines of each one-hop sibling read) for one module's source."""
    tree = ast.parse(text)
    tainted: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            hops = _hops(node.value, tainted)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if hops is not None:
                for target in targets:
                    if isinstance(target, ast.Name):
                        tainted[target.id] = hops
    roots: list[int] = []
    siblings: list[int] = []

    def visit(node: ast.AST) -> None:
        hops = None if isinstance(node, ast.Name) else _hops(node, tainted)
        line = getattr(node, "lineno", 0)
        if hops is not None and hops >= 2:
            roots.append(line)
            return
        if hops == 1:
            siblings.append(line)
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return sorted(roots), sorted(siblings)


def _scope_bindings(body: list[ast.stmt]) -> Counter[str]:
    counts: Counter[str] = Counter()
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            counts[node.name] += 1
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                counts[(alias.asname or alias.name).split(".")[0]] += 1
        elif isinstance(node, ast.ExceptHandler) and node.name:
            counts[node.name] += 1
        stack.extend(ast.iter_child_nodes(node))
    return counts


def _module_constants(tree: ast.Module) -> dict[str, str]:
    bound = _scope_bindings(tree.body)
    consts: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and bound[target.id] == 1:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                consts[target.id] = value.value
    return consts


def _target_text(node: ast.expr, consts: dict[str, str], shadow: frozenset[str]) -> str | None:
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return None if node.id in shadow else consts.get(node.id)
    if not isinstance(node, ast.JoinedStr):
        return None
    parts: list[str] = []
    for piece in node.values:
        if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
            parts.append(piece.value)
        elif isinstance(piece, ast.FormattedValue) and piece.conversion == -1 and piece.format_spec is None:
            inner = _target_text(piece.value, consts, shadow) if isinstance(piece.value, ast.Name) else None
            if inner is None:
                return None
            parts.append(inner)
        else:
            return None
    return "".join(parts)


def _first_target(node: ast.Call) -> ast.expr | None:
    if node.args:
        return node.args[0]
    return next((kw.value for kw in node.keywords if kw.arg == "target"), None)


def patch_sites(text: str) -> list[int] | None:
    """Lines of each patch/setattr call whose target text names a resolver ROOT; None when the text does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    consts = _module_constants(tree)
    lines: list[int] = []

    def visit(node: ast.AST, shadow: frozenset[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            params = [*a.posonlyargs, *a.args, *a.kwonlyargs, *(x for x in (a.vararg, a.kwarg) if x)]
            shadow = shadow | {x.arg for x in params} | set(_scope_bindings(node.body))
        if isinstance(node, ast.Call) and _call_name(node) in _PATCH_CALLS:
            target = _first_target(node)
            name = _target_text(target, consts, shadow) if target is not None else None
            if name is not None and (name in _RESOLVER_EXACT or _RESOLVER_ROOT.match(name)):
                lines.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child, shadow)

    visit(tree, frozenset())
    return sorted(lines)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return _common.run(["git", *args], cwd=str(root), capture_output=True)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _count(text: str) -> int | None:
    try:
        return len(root_sites(text)[0])
    except (SyntaxError, ValueError):
        return None


def _changed(root: Path, base: str, failed: list[str]) -> list[tuple[str, str]] | None:
    """(old_path, new_path) for each added, modified, renamed or copied core .py plus untracked ones; deletions are ignored."""
    diff = _git(root, "diff", "-z", "--name-status", "-M", base, "--", *GLOBS)
    if diff.returncode != 0:
        failed.append(f"file-location roots: git diff against {base} failed: {_decode(diff.stderr).strip()}")
        return None
    tokens = [t for t in _decode(diff.stdout).split("\0") if t]
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(tokens):
        status = tokens[i][0]
        if status in ("R", "C"):
            old, new = tokens[i + 1], tokens[i + 2]
            i += 3
        else:
            old = new = tokens[i + 1]
            i += 2
        if status != "D":
            pairs.append((old, new))
    listing = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *GLOBS)
    if listing.returncode != 0:
        failed.append(f"file-location roots: untracked listing failed: {_decode(listing.stderr).strip()}")
        return None
    pairs.extend((p, p) for p in _decode(listing.stdout).split("\0") if p)
    return [(old, new) for old, new in pairs if new not in EXEMPT]


def _test_changes(root: Path, base: str, failed: list[str]) -> list[tuple[str | None, str | None]] | None:
    """(base path, head path) per changed test file; None marks an absent side (added, deleted or untracked)."""
    diff = _git(root, "diff", "-z", "--name-status", "-M", base, "--", TEST_GLOB)
    if diff.returncode != 0:
        failed.append(f"file-location roots: git diff of tests/ against {base} failed: {_decode(diff.stderr).strip()}")
        return None
    tokens = [t for t in _decode(diff.stdout).split("\0") if t]
    pairs: list[tuple[str | None, str | None]] = []
    i = 0
    while i < len(tokens):
        status = tokens[i][0]
        if status in ("R", "C"):
            pairs.append((tokens[i + 1] if status == "R" else None, tokens[i + 2]))
            i += 3
            continue
        path = tokens[i + 1]
        pairs.append((path if status != "A" else None, path if status != "D" else None))
        i += 2
    listing = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", TEST_GLOB)
    if listing.returncode != 0:
        failed.append(f"file-location roots: untracked tests/ listing failed: {_decode(listing.stderr).strip()}")
        return None
    pairs.extend((None, p) for p in _decode(listing.stdout).split("\0") if p)
    return [(old, new) for old, new in pairs if old not in PATCH_EXEMPT and new not in PATCH_EXEMPT]


def _check_patch_sites(root: Path, base: str, changes: list[tuple[str | None, str | None]], failed: list[str]) -> None:
    base_total = head_total = 0
    where: list[str] = []
    for old, new in changes:
        if old is not None:
            shown = _git(root, "show", f"{base}:{old}")
            base_total += len(patch_sites(_decode(shown.stdout)) or []) if shown.returncode == 0 else 0
        if new is not None and (root / new).is_file():
            found = patch_sites(_decode((root / new).read_bytes())) or []
            head_total += len(found)
            if found:
                where.append(f"{new}:{','.join(str(n) for n in found)}")
    if head_total > base_total:
        failed.append(
            f"tests: resolver ROOT patch targets rose from {base_total} to {head_total} ({'; '.join(where)}); {_PATCH_FIX}"
        )


@registry.register("validate_file_location_roots", owner="platform")
def validate_file_location_roots(failed: list[str], root: Path | None = None) -> None:
    """Fail when a changed core file's module-location roots, or the diff's test ROOT patch targets, rise over the base."""
    try:
        _scan(failed, root)
    except OSError as exc:
        failed.append(f"file-location roots: the check stopped at a file it cannot read: {exc}")
        registry.examined(0, unit="source_files")


def _scan(failed: list[str], root: Path | None) -> None:
    tree = Path(root) if root is not None else _common.ROOT
    base: str | None = None
    unusable = False
    try:
        base = _common.status_diff_base(root)
    except RuntimeError as exc:
        unusable = True
        failed.append(f"file-location roots: no usable base: {exc}")
    scanned = _repo_paths.check_repo_paths(tree, base, failed)
    if unusable:
        registry.examined(scanned, unit="source_files")
        return
    if base is None:
        registry.skipped(
            f"no base ref resolves (neither the push-context base nor the merge base with origin/main); "
            f"the package scan covered {scanned} shipping modules"
        )
        return
    pairs = _changed(tree, base, failed)
    if pairs is None:
        registry.examined(scanned, unit="source_files")
        return
    for old, new in pairs:
        head = _count(_decode((tree / new).read_bytes()))
        if head is None:
            failed.append(f"file-location roots: {new} does not parse; fix its syntax")
            continue
        shown = _git(tree, "show", f"{base}:{old}")
        base_count = _count(_decode(shown.stdout)) if shown.returncode == 0 else 0
        if base_count is None:
            continue
        if head > base_count:
            lines = ", ".join(str(n) for n in root_sites(_decode((tree / new).read_bytes()))[0])
            failed.append(f"{new}: module-location roots rose from {base_count} to {head} (lines {lines}); {_fix(new)}")
    try:
        gated_of = _repo_paths.gated_counter(tree, base)
    except _repo_paths.LOAD_ERRORS as exc:
        failed.append(f"zero lock: gated repository paths cannot be counted, so no directory is held to zero of them: {exc}")
        gated_of = _repo_paths.none_gated
    _zero_lock.check_zero_dirs(
        tree,
        base,
        pairs,
        failed,
        roots_of=lambda text: root_sites(text)[0],
        gated_of=gated_of,
        trees=TREES,
        exempt=EXEMPT,
    )
    scanned += _config_role_reads.check_config_role_reads(tree, base, failed)
    _role_homes.check_role_homes(tree, failed)
    changes = _test_changes(tree, base, failed)
    if changes is None:
        registry.examined(scanned, unit="source_files")
        return
    _check_patch_sites(tree, base, changes, failed)

    def base_text(rel: str) -> str | None:
        shown = _git(tree, "show", f"{base}:{rel}")
        return _decode(shown.stdout) if shown.returncode == 0 else None

    _moved_imports.check_moved_imports(tree, [*pairs, *changes], base_text, failed)
    registry.examined(len(pairs) + len(changes) + scanned, unit="source_files")


def _package(rel: str) -> str:
    for tree in sorted(TREES, key=len, reverse=True):
        if rel.startswith(tree + "/"):
            rest = rel[len(tree) + 1 :].split("/")
            return tree if len(rest) == 1 else f"{tree}/{rest[0]}"
    return rel


def census(root: Path) -> dict[str, tuple[int, int]]:
    """Per package: (counted roots, one-hop sibling reads) across every tracked core .py file."""
    listing = _git(root, "ls-files", "-z", "--", *GLOBS)
    roots_by: Counter[str] = Counter()
    sibs_by: Counter[str] = Counter()
    for rel in (p for p in _decode(listing.stdout).split("\0") if p and p not in EXEMPT):
        try:
            found, sib = root_sites((root / rel).read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError, OSError):
            continue
        roots_by[_package(rel)] += len(found)
        sibs_by[_package(rel)] += len(sib)
    return {pkg: (roots_by[pkg], sibs_by[pkg]) for pkg in sorted(set(roots_by) | set(sibs_by))}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--census"]:
        table = census(_common.ROOT)
        for pkg, (found, sib) in table.items():
            print(f"{pkg}: roots={found} sibling_reads={sib}")
        print(f"TOTAL: roots={sum(v[0] for v in table.values())} sibling_reads={sum(v[1] for v in table.values())}")
        for line in _repo_paths.census_lines(_common.ROOT):
            print(line)
        print(f"config role reads: {_config_role_reads.census_count(_common.ROOT)}")
        return 0
    failed: list[str] = []
    validate_file_location_roots(failed)
    for line in failed:
        print(line)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
