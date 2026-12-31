"""Pytest node ids for the graduated-record standing re-run: static resolution (rec-4831, rec-4115's design), and
the failing ids a red run printed (failure_summary, rec-6146).

Pure ast: no pytest import, no collection. A node id "path.py[::Class[::Nested]]::function[param]" resolves
when the file exists and the Class/function segments are found by an ast walk (a "[...]" parameter suffix is
stripped, so a stale parameter id still resolves -- a declared residual). Flags are skipped, and the value
of a flag that takes one (-k, -m, ...) is skipped with it.

pytest_arg_lists classifies a record as suite-covered. It reads a test_selector, a plain pytest argv, a bash -c
script of plain pytest calls, and a command_output_matches over a plain pytest argv that looks only for a passed
count. A bash -c pytest call with no path argument counts as covered, because the suite runs the whole tree.
"""

from __future__ import annotations

import ast
import re
import shlex
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

_VALUED_FLAGS = frozenset(
    {
        "-k",
        "-m",
        "-p",
        "-n",
        "-c",
        "-o",
        "--deselect",
        "--ignore",
        "--ignore-glob",
        "--maxfail",
        "--rootdir",
        "--basetemp",
        "--junitxml",
        "--durations",
        "--timeout",
    }
)
_WRAPPED_FLAGS = frozenset({"-q", "--no-cov"})
# An output pattern that says only that pytest reported passes: "3 passed", "\d+ passed", " passed" or "passed".
_PASSED_COUNT_RE = re.compile(r"(?:[0-9]+ | |\\d\+ )?passed")
# Anything bash reads differently from shlex: a script holding one is executed, never read.
_SHELL_CHARS = frozenset("&|<>$`;(){}*?~#\\\r")
_TRIVIAL_BASES = frozenset({"object", "TestCase", "unittest.TestCase"})
_SUMMARY_BANNER_RE = re.compile(r"^=+ short test summary info =+$")
_COUNT_LINE_RE = re.compile(r"^(?:=+ )?((?:\d+ [a-z ]+(?:, )?)+|no tests ran) in [\d.]+s\b")
# Under CI pytest prints a multi-line message whole in the summary, so a line counts only when it has a node id's shape.
_NODE_ID_RE = re.compile(r"^[^\s:\[\]]+\.py(?:::[\w.]+)*(?:\[.*\])?$")
_MAX_FAILING = 5
_MAX_ID_CHARS = 300


def _failing_id(line: str) -> str | None:
    """The node id of a short-summary line, without its message (it can echo values, and CI logs are public)."""
    kind, _, rest = line.partition(" ")
    if kind not in ("FAILED", "ERROR") or not rest:
        return None
    head = rest.split(" - ", 1)[0]
    if "[" in head and not head.endswith("]"):
        param, closed, _ = rest.partition("] - ")
        head = param + "]" if closed else rest
    return head if _NODE_ID_RE.match(head) else None


def failure_summary(output: str) -> str:
    """ "failing: <id>, <id> (+N more); 1 failed, 2 passed" from a pytest run's output, or "" when it prints neither.

    Reads from the last summary banner on, so a pytest run nested in a test's captured output is not mistaken for this one.
    """
    lines = [line.rstrip() for line in output.splitlines()]
    banners = [i for i, line in enumerate(lines) if _SUMMARY_BANNER_RE.match(line)]
    counted = [(i, match.group(1)) for i, line in enumerate(lines) if (match := _COUNT_LINE_RE.match(line))]
    ids: set[str] = set()
    if banners:
        # The summary ends at its count line; stderr is appended after it.
        end = max((i for i, _ in counted if i > banners[-1]), default=len(lines))
        ids = {found for line in lines[banners[-1] : end] if (found := _failing_id(line))}
    counts = [text for _, text in counted]
    parts: list[str] = []
    if ids:
        shown = [i if len(i) <= _MAX_ID_CHARS else i[:_MAX_ID_CHARS] + "..." for i in sorted(ids)[:_MAX_FAILING]]
        more = f" (+{len(ids) - _MAX_FAILING} more)" if len(ids) > _MAX_FAILING else ""
        parts.append(f"failing: {', '.join(shown)}{more}")
    if counts:
        parts.append(counts[-1])
    return "; ".join(parts)


def _argv_pytest_args(argv: list[str], heads: tuple[str, ...]) -> list[str] | None:
    if len(argv) >= 3 and argv[0] in heads and argv[1:3] == ["-m", "pytest"]:
        return argv[3:]
    return None


def _suite_path(arg: str, root: Path) -> bool:
    """Whether the full tier's unit run covers this argument: tests under tests/ that pytest collects by name."""
    file_part, names = _split(arg)
    path = PurePosixPath(file_part)
    if not file_part.startswith("tests/") or ".." in path.parts or "[" in file_part:
        return False
    # A helper or an empty directory fails when run by name, so it is run rather than resolved.
    if names and not (names[-1].startswith(("test_", "Test")) and all(n.startswith("Test") for n in names[:-1])):
        return False
    return fnmatchcase(path.name, "test_*.py") or any((root / path).rglob("test_*.py"))


def _suite_args(argv: list[str], root: Path, heads: tuple[str, ...]) -> list[str] | None:
    """The arguments of a pytest argv that uses only -q and --no-cov and only paths the suite runs, else None."""
    args = _argv_pytest_args(argv, heads)
    if args is None or not all(a in _WRAPPED_FLAGS if a.startswith("-") else _suite_path(a, root) for a in args):
        return None
    return args


def _segment_args(segment: str, root: Path, heads: tuple[str, ...]) -> list[str] | None:
    if _SHELL_CHARS.intersection(segment):
        return None
    try:
        return _suite_args(shlex.split(segment), root, heads)
    except ValueError:
        return None


def _script_arg_lists(script: str, root: Path, heads: tuple[str, ...]) -> list[list[str]] | None:
    """One argument list per pytest command of a bash -c script that holds nothing else."""
    # A line ending in && continues on the next; any other empty side of && is a bash syntax error.
    joined = re.sub(r"&&[ \t]*\n[ \t\n]*(?=[^ \t\n])", "&& ", script)
    lists = [_segment_args(s, root, heads) for line in joined.split("\n") if line.strip(" \t") for s in line.split("&&")]
    found = [args for args in lists if args is not None]
    return found if found and len(found) == len(lists) else None


def pytest_arg_lists(row: dict, root: Path, heads: tuple[str, ...]) -> list[list[str]] | None:
    """The pytest argument lists of a suite-covered record, else None; `heads` are the interpreters that count."""
    spec = row.get("check_spec") or {}
    slot = row.get("primitive_slot")
    if slot == "test_selector":
        return [[str(spec.get("node_id", ""))]]
    argv = [str(a) for a in spec.get("command") or []]
    if slot == "command_output_matches" and spec.get("use_regex") is True:
        expected = spec.get("expected")
        counted = isinstance(expected, str) and _PASSED_COUNT_RE.fullmatch(expected)
        args = _suite_args(argv, root, heads) if counted else None
        return [args] if args and node_arguments(args) else None
    if slot != "command_exit_zero":
        return None
    if len(argv) == 3 and argv[:2] == ["bash", "-c"]:
        return _script_arg_lists(argv[2], root, heads)
    args = _argv_pytest_args(argv, heads)
    return None if args is None else [args]


def node_arguments(args: list[str]) -> list[str]:
    """The path/node-id arguments of a pytest argument list, flags and flag values removed."""
    nodes: list[str] = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg.startswith("-"):
            skip_next = arg in _VALUED_FLAGS
            continue
        nodes.append(arg)
    return nodes


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def _is_integration_marker(node: ast.AST) -> bool:
    if isinstance(node, (ast.List, ast.Tuple)):
        return any(_is_integration_marker(elt) for elt in node.elts)
    return _dotted(node).endswith("mark.integration")


def _module_marked(tree: ast.Module) -> bool:
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets):
            if _is_integration_marker(stmt.value):
                return True
    return False


def _decorated(node: ast.AST) -> bool:
    return any(_is_integration_marker(d) for d in getattr(node, "decorator_list", []))


def _class_body_marked(cls: ast.ClassDef) -> bool:
    if _decorated(cls):
        return True
    for stmt in cls.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets):
            if _is_integration_marker(stmt.value):
                return True
    return False


def _any_integration(tree: ast.Module) -> bool:
    if _module_marked(tree):
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and _class_body_marked(node):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _decorated(node):
            return True
    return False


def _find_member(body: list[ast.stmt], name: str) -> ast.AST | None:
    for stmt in body:
        if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == name:
            return stmt
    return None


def _has_foreign_base(cls: ast.ClassDef, tree: ast.Module, seen: frozenset[str] = frozenset()) -> bool:
    for base in cls.bases:
        name = _dotted(base)
        if name in _TRIVIAL_BASES:
            continue
        local = _find_member(tree.body, name)
        if isinstance(local, ast.ClassDef) and local.name not in seen:
            if _has_foreign_base(local, tree, seen | {cls.name}):
                return True
            continue
        return True
    return False


def _inherited_member(cls: ast.ClassDef, tree: ast.Module, name: str, seen: frozenset[str] = frozenset()) -> bool:
    for base in cls.bases:
        local = _find_member(tree.body, _dotted(base))
        if isinstance(local, ast.ClassDef) and local.name not in seen:
            if _find_member(local.body, name) is not None or _inherited_member(local, tree, name, seen | {cls.name}):
                return True
    return False


def _walk_segments(tree: ast.Module, segments: list[str]) -> tuple[bool, list[ast.AST]]:
    """(resolved, nodes along the path). A class with a foreign base resolves leniently."""
    body = tree.body
    chain: list[ast.AST] = []
    for index, segment in enumerate(segments):
        member = _find_member(body, segment)
        if member is None:
            owner = chain[-1] if chain else None
            if isinstance(owner, ast.ClassDef) and (_inherited_member(owner, tree, segment) or _has_foreign_base(owner, tree)):
                return True, chain
            return False, chain
        chain.append(member)
        if index < len(segments) - 1:
            if not isinstance(member, ast.ClassDef):
                return False, chain
            body = member.body
    return True, chain


def _split(node_id: str) -> tuple[str, list[str]]:
    parts = node_id.split("::")
    segments = [p.split("[", 1)[0] for p in parts[1:]]
    return parts[0], segments


def unresolved_nodes(args: list[str], root: Path) -> list[str]:
    """The node ids among `args` that do not resolve against the tree at `root`."""
    missing: list[str] = []
    for node_id in node_arguments(args):
        file_part, segments = _split(node_id)
        target = root / file_part
        if not target.exists():
            missing.append(node_id)
            continue
        if not segments:
            continue
        tree = _parse(target) if target.is_file() else None
        if tree is None:
            missing.append(node_id)
            continue
        ok, _ = _walk_segments(tree, segments)
        if not ok:
            missing.append(node_id)
    return missing


def can_select_integration(args: list[str], root: Path) -> bool:
    """Whether some argument can select an integration-marked test (a -k expression is not evaluated)."""
    for node_id in node_arguments(args):
        file_part, segments = _split(node_id)
        target = root / file_part
        files = [target] if target.is_file() else sorted(target.rglob("*.py")) if target.is_dir() else []
        for path in files:
            tree = _parse(path)
            if tree is None:
                continue
            if not segments:
                if _any_integration(tree):
                    return True
                continue
            if _module_marked(tree):
                return True
            ok, chain = _walk_segments(tree, segments)
            if ok and any(isinstance(n, ast.ClassDef) and _class_body_marked(n) or _decorated(n) for n in chain):
                return True
    return False
