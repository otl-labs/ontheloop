"""New gh, aws and docker command lines, and vendor SDK imports by string, fail (rec-5816; the gap Decision 293 names).

A command line is a list literal whose first item is the program's name or path, a lookup of it such as which("gh"), or a
name the same file binds to either, wherever the list stands: most are built outside the subprocess call. An import by
string is import_module or __import__ of a vendor_families name, or one inside a `-c` program text.

Calls are counted per file and vendor in this tree and at the diff base, so no list of today's calls is kept (Decision 187
cl.1). A file may gain a call only at the base location of an adapter that family_adapters lists for that vendor, or when
this change removes a call with the same leading words from another file; one removed call pays for one new call.

This is a tripwire for drift, not a sandbox. Not seen (rec-7392 owns them): a program held in a parameter default, an
attribute or another module; a tuple; a launcher such as env before the program; text a shell runs; a new use of a
wrapper the file already has; other vendors' programs; shell scripts, workflow steps and raw HTTP.

CLI: bin/venv-python -m scripts.checks.deps.vendor_cli_boundary --list
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
from collections import Counter
from pathlib import Path

from scripts.checks import _common, registry
from scripts.checks._testpaths import TestRootsError, require_test_roots
from scripts.checks.contracts import _port_registry
from scripts.checks.deps.validate_vendor_sdk_boundary import _BOUNDARY, _PORTS, _parse_boundary, _ports_adapters
from scripts.checks.verification._graduation_git import GraduationError, read_blobs_at_ref
from scripts.paths import role_rel

PROGRAMS = ("aws", "docker", "gh")
FIX = (
    "call it through a function that already runs it, or put it in an adapter that docs/contracts/import-boundary.yaml "
    "family_adapters lists for that vendor on main (a vendor with no family there needs one, with the operator's approval); "
    "a list of names that is no command line is written as a tuple"
)
_MAYBE = re.compile(r"""["'/](?:aws|docker|gh)["']|import_module|__import__|["']-c["']""")
_IMPORTED = re.compile(r"\b(?:import|from)\s+(\w+)")
Words = tuple[str, ...]
Calls = dict[tuple[str, str], Counter[Words]]


class ReadError(Exception):
    """A side of the comparison that cannot be read; the check fails and never skips."""


def _text(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _program(text: str | None) -> str | None:
    name = (text or "").rsplit("/", 1)[-1]
    return name if name in PROGRAMS else None


def _named(node: ast.expr | None, bound: dict[str, str]) -> str | None:
    """The program an expression names: its text, a name bound to one, or a lookup of one, as in which("gh")."""
    if isinstance(node, ast.Name):
        return bound.get(node.id)
    if isinstance(node, ast.Call):
        node = node.args[0] if node.args else None
    return _program(_text(node))


def _bound(tree: ast.AST) -> dict[str, str]:
    """The names this file assigns a program to, or an earlier such name, at any depth."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and (program := _named(node.value, out)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            out |= {t.id: program for t in targets if isinstance(t, ast.Name)}
    return out


def _leading_words(items: list[ast.expr]) -> Words:
    words: list[str] = []
    for item in items:
        if (text := _text(item)) is None:
            break
        words.append(text)
    return tuple(words)


def _string_imports(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Call) and node.args:
        called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        return [(_text(node.args[0]) or "").split(".")[0]] if called in ("import_module", "__import__") else []
    if isinstance(node, ast.List):
        texts = [_text(item) for item in node.elts]
        return [m for flag, code in zip(texts, texts[1:], strict=False) if flag == "-c" for m in _IMPORTED.findall(code or "")]
    return []


def calls_in(source: str, imports: frozenset[str]) -> list[tuple[str, Words]]:
    """Every (vendor name, leading words) of one file."""
    if not _MAYBE.search(source):
        return []
    found: list[tuple[str, Words]] = []
    tree = ast.parse(source)
    bound = _bound(tree)
    for node in ast.walk(tree):
        found += [(name, ("import", name)) for name in _string_imports(node) if name in imports]
        if isinstance(node, ast.List) and node.elts and (program := _named(node.elts[0], bound)):
            found.append((program, (program, *_leading_words(node.elts[1:]))))
    return found


def _read(files: dict[str, str], imports: frozenset[str]) -> Calls:
    out: Calls = {}
    for rel, source in files.items():
        try:
            for name, words in calls_in(source, imports):
                out.setdefault((rel, name), Counter())[words] += 1
        except (SyntaxError, ValueError) as exc:
            raise ReadError(f"{rel} does not parse: {exc}") from exc
    return out


def _git(root: Path, *args: str) -> list[str]:
    shown = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    if shown.returncode != 0:
        raise ReadError(f"git {args[0]} exited {shown.returncode}: {shown.stderr.decode('utf-8', 'replace').strip()}")
    return [f for f in shown.stdout.decode("utf-8").split("\0") if f]


def _python(files: list[str], tests: tuple[str, ...]) -> list[str]:
    return sorted({f for f in files if f.endswith(".py") and not f.startswith(tuple(f"{t}/" for t in tests))})


def tree_files(root: Path) -> dict[str, str]:
    """Every Python file of the work tree outside the declared test roots."""
    try:
        listed = _python(_git(root, "ls-files", "-zco", "--exclude-standard"), require_test_roots(root))
        return {f: (root / f).read_text(encoding="utf-8") for f in listed if (root / f).is_file()}
    except (TestRootsError, OSError, UnicodeDecodeError) as exc:
        raise ReadError(f"{type(exc).__name__}: {exc}") from exc


def _base(root: Path, base: str) -> tuple[dict[str, str], dict[str, str]]:
    """The base's Python files, and its adapter and boundary contracts."""
    try:
        listed = _python(_git(root, "ls-tree", "-rz", "--name-only", base), require_test_roots(root))
        named = (_BOUNDARY, _PORTS, role_rel(_port_registry.ROLE))
        blobs = read_blobs_at_ref(base, [*listed, *named], root)
    except (TestRootsError, GraduationError) as exc:
        raise ReadError(str(exc)) from exc
    contracts = {rel: blobs.pop(rel) for rel in named if rel in blobs}
    return blobs, contracts


def _families(text: str | None, where: str) -> dict:
    if text is None:
        raise ReadError(f"{_BOUNDARY} ({where}) is absent")
    boundary, errs = _parse_boundary(text, where)
    if boundary is None:
        raise ReadError("; ".join(errs))
    return boundary


def adapter_locations(contracts: dict[str, str], base: str) -> dict[str, list[str]]:
    """Vendor name -> the locations of the implemented adapters its family lists. A program is the family it is named after."""
    boundary = _families(contracts.get(_BOUNDARY), "base")
    located, errs = _ports_adapters(contracts.get(_PORTS), contracts.get(role_rel(_port_registry.ROLE)), base)
    if errs:
        raise ReadError("; ".join(errs))
    out: dict[str, list[str]] = {}
    for family, adapters in boundary["family_adapters"].items():
        places = [place for a in adapters if (place := located.get(a))]
        out |= dict.fromkeys((family, *boundary["vendor_families"][family]), places)
    return out


def _inside(rel: str, places: list[str]) -> bool:
    return any(rel == p or (not p.endswith(".py") and rel.startswith(p.rstrip("/") + "/")) for p in places)


def unpaid(head: Calls, base: Calls, places: dict[str, list[str]]) -> list[tuple[str, str, int, list[Words]]]:
    """(file, vendor, calls gained, the new ones) for each file that no adapter location excuses and no removal pays for."""
    net = {key: head.get(key, Counter()).total() - base.get(key, Counter()).total() for key in head.keys() | base.keys()}
    freed = {key: -n for key, n in net.items() if n < 0}
    gone = {key: base[key] - head.get(key, Counter()) for key in freed}
    out = []
    for key in sorted(k for k, n in net.items() if n > 0):
        rel, name = key
        if _inside(rel, places.get(name, [])):
            continue
        new, owed = list((head[key] - base.get(key, Counter())).elements()), net[key]
        for words in list(new):
            payer = next((k for k in sorted(freed) if k[1] == name and freed[k] and gone[k][words]), None)
            if payer and owed:
                freed[payer], gone[payer][words], owed = freed[payer] - 1, gone[payer][words] - 1, owed - 1
                new.remove(words)
        if owed:
            out.append((rel, name, owed, new))
    return out


@registry.register("validate_vendor_cli_boundary", owner="platform")
def validate_vendor_cli_boundary(failed: list[str], root: Path | None = None) -> None:
    """Fail when a file gains a gh, aws or docker command line, or a vendor SDK import by string, against the diff base."""
    print("\n=== Vendor command lines stay in adapters (rec-5816) ===")
    label = "Vendor CLI boundary"
    root = (root or _common.ROOT).resolve()
    side = "this tree"
    try:
        files = tree_files(root)
        registry.examined(len(files), unit="Python files")
        path = root / _BOUNDARY
        families = _families(path.read_text(encoding="utf-8") if path.is_file() else None, "HEAD")["vendor_families"]
        imports = frozenset(name for names in families.values() for name in names)
        head = _read(files, imports)
        side = "the diff base"
        base = _common.status_diff_base(root=root)
        if base is None:
            raise ReadError("none resolves, so new calls cannot be told from old ones; run git fetch origin main")
        blobs, contracts = _base(root, base)
        before, places = _read(blobs, imports), adapter_locations(contracts, base)
    except (ReadError, OSError, UnicodeDecodeError, RuntimeError) as exc:
        failed.append(f"{label}: {side}: {exc}")
        return
    for rel, name, count, new in unpaid(head, before, places):
        shown = "; ".join(" ".join(words) for words in new)
        failed.append(f"{label}: {rel} gains {count} {name} call(s) outside an adapter (new here: {shown}); {FIX}")
        print(f"  FAIL: {rel}: {shown}")
    print(f"  {sum(c.total() for c in head.values())} call(s) remain, {sum(c.total() for c in before.values())} at the base")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vendor_cli_boundary")
    parser.add_argument("--list", action="store_true", required=True, help="print every remaining call")
    parser.parse_args(argv)
    families = _families((_common.ROOT / _BOUNDARY).read_text(encoding="utf-8"), "HEAD")["vendor_families"]
    calls = _read(tree_files(_common.ROOT), frozenset(n for names in families.values() for n in names))
    for (rel, name), counted in sorted(calls.items()):
        print(f"{rel}: {name} {counted.total()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
