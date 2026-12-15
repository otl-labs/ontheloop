"""The project's declared pytest test roots, read once for every check helper (rec-6025).

Stdlib only; nothing runs at import. ``declared_test_roots`` never raises: it returns one of three states, so a
caller picks its own loud behaviour for ``undeclared`` and ``invalid``.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.paths.roles import bad_path

PYPROJECT_REL = "pyproject.toml"
_HIGHER_PRECEDENCE = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_GLOB_CHARS = frozenset("*?[]{}")


@dataclass(frozen=True)
class TestRoots:
    __test__ = False

    state: str
    roots: tuple[str, ...] = ()
    reason: str = ""


class TestRootsError(ValueError):
    __test__ = False


def _undeclared(reason: str) -> TestRoots:
    return TestRoots("undeclared", (), reason)


def _invalid(reason: str) -> TestRoots:
    return TestRoots("invalid", (), reason)


def _entry_problem(entry: Any, project_root: Path) -> str | None:
    if not isinstance(entry, str):
        return f"testpaths entry {entry!r} is not a string"
    if entry in ("", ".", "./"):
        return f"testpaths entry {entry!r} names the whole project"
    if "\\" in entry:
        return f"testpaths entry {entry!r} holds a backslash"
    if entry.startswith("/") or (len(entry) > 1 and entry[1] == ":"):
        return f"testpaths entry {entry!r} is absolute"
    if _GLOB_CHARS & set(entry):
        return f"testpaths entry {entry!r} holds a glob character"
    stripped = entry[2:] if entry.startswith("./") else entry
    stripped = stripped.rstrip("/")
    if not stripped:
        return f"testpaths entry {entry!r} names the whole project"
    shape = bad_path(stripped)
    if shape is not None:
        return f"testpaths entry {entry!r} {shape}"
    root = project_root.resolve()
    if (project_root / stripped).resolve() != root / stripped:
        return f"testpaths entry {entry!r} passes through a symlink"
    return None


def _normalise(entry: str) -> str:
    stripped = entry[2:] if entry.startswith("./") else entry
    return stripped.rstrip("/")


def collapse_roots(roots: Iterable[str]) -> tuple[str, ...]:
    unique = sorted(set(roots))
    kept: list[str] = []
    for root in unique:
        if not any(root == k or root.startswith(k + "/") for k in kept):
            kept.append(root)
    return tuple(kept)


def roots_from_pyproject_text(text: str, project_root: Path) -> TestRoots:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return _invalid(f"{PYPROJECT_REL} does not parse: {exc}")
    tool = data.get("tool", {})
    if not isinstance(tool, dict):
        return _invalid(f"{PYPROJECT_REL} [tool] is not a table")
    native = tool.get("pytest")
    if native is not None and not isinstance(native, dict):
        return _invalid(f"{PYPROJECT_REL} [tool.pytest] is not a table")
    if isinstance(native, dict) and "ini_options" in native and len(native) > 1:
        return _invalid(f"{PYPROJECT_REL} [tool.pytest] has keys beside ini_options (native mode is not read)")
    ini = native.get("ini_options") if isinstance(native, dict) else None
    if "ini_options" in (native or {}) and not isinstance(ini, dict):
        return _invalid(f"{PYPROJECT_REL} [tool.pytest.ini_options] is not a table")
    if not isinstance(ini, dict) or "testpaths" not in ini:
        return _undeclared(f"{PYPROJECT_REL} declares no [tool.pytest.ini_options] testpaths (native mode is not read)")
    declared = ini["testpaths"]
    if not isinstance(declared, list) or not declared:
        return _invalid(f"{PYPROJECT_REL} testpaths must be a non-empty list")
    for entry in declared:
        problem = _entry_problem(entry, project_root)
        if problem:
            return _invalid(problem)
    existing = [r for r in (_normalise(e) for e in declared) if (project_root / r).is_dir()]
    if not existing:
        return _invalid(f"{PYPROJECT_REL} testpaths names no existing directory")
    return TestRoots("declared", collapse_roots(existing), "")


def declared_test_roots(project_root: Path) -> TestRoots:
    for name in _HIGHER_PRECEDENCE:
        if (project_root / name).exists():
            return _invalid(f"{name} outranks {PYPROJECT_REL} in pytest's config order and is not read")
    path = project_root / PYPROJECT_REL
    if not path.exists() and not path.is_symlink():
        return _undeclared(f"no {PYPROJECT_REL} in the project root, so testpaths are undeclared")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _invalid(f"{PYPROJECT_REL} cannot be read: {exc}")
    return roots_from_pyproject_text(text, project_root)


def require_test_roots(project_root: Path) -> tuple[str, ...]:
    result = declared_test_roots(project_root)
    if result.state != "declared":
        raise TestRootsError(result.reason)
    return result.roots
