"""The project's first-party source packages, read once for every check and graph helper (rec-6814).

The one list is pyproject.toml's [tool.mypy] files: one project-relative package directory per entry. The import name is
the entry's last part and the directory that must be on the import path is its parent, so nothing else is stored. Stdlib
only; nothing runs at import.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from scripts.checks._testpaths import PYPROJECT_REL, entry_problem

DECLARATION = f"{PYPROJECT_REL} [tool.mypy] files"


@dataclass(frozen=True)
class SourceRoot:
    directory: str

    @property
    def name(self) -> str:
        return self.directory.rsplit("/", 1)[-1]

    @property
    def base(self) -> str:
        return self.directory.rpartition("/")[0] or "."


@dataclass(frozen=True)
class SourceRoots:
    state: str
    roots: tuple[SourceRoot, ...] = ()
    reason: str = ""


class SourceRootsError(ValueError):
    pass


def _problem(entry: object, project_root: Path | None) -> str | None:
    problem = entry_problem(entry, project_root, "files")
    if problem:
        return problem
    return None if Path(str(entry)).name.isidentifier() else f"files entry {entry!r} does not end in an import name"


def source_roots_from_pyproject_text(text: str, project_root: Path | None = None) -> SourceRoots:
    try:
        tool = tomllib.loads(text).get("tool", {})
    except tomllib.TOMLDecodeError as exc:
        return SourceRoots("invalid", (), f"{PYPROJECT_REL} does not parse: {exc}")
    mypy = tool.get("mypy", {}) if isinstance(tool, dict) else {}
    if not isinstance(mypy, dict) or "files" not in mypy:
        return SourceRoots("undeclared", (), f"{DECLARATION} is not declared")
    declared = mypy["files"]
    if not isinstance(declared, list) or not declared:
        return SourceRoots("invalid", (), f"{DECLARATION} must be a non-empty list")
    for entry in declared:
        problem = _problem(entry, project_root)
        if problem:
            return SourceRoots("invalid", (), f"{PYPROJECT_REL} {problem}")
    roots = tuple(SourceRoot(str(e).removeprefix("./").rstrip("/")) for e in declared)
    if len({r.name for r in roots}) != len(roots):
        return SourceRoots("invalid", (), f"{DECLARATION} holds two entries with one import name")
    return SourceRoots("declared", roots)


def declared_source_roots(project_root: Path) -> SourceRoots:
    try:
        text = (project_root / PYPROJECT_REL).read_text(encoding="utf-8")
    except FileNotFoundError:
        return SourceRoots("undeclared", (), f"no {PYPROJECT_REL} in the project root, so {DECLARATION} is not declared")
    except (OSError, UnicodeDecodeError) as exc:
        return SourceRoots("invalid", (), f"{PYPROJECT_REL} cannot be read: {exc}")
    return source_roots_from_pyproject_text(text, project_root)


def require_source_roots(project_root: Path) -> tuple[SourceRoot, ...]:
    result = declared_source_roots(project_root)
    if result.state != "declared":
        raise SourceRootsError(result.reason)
    return result.roots


def prefixes(roots: Iterable[SourceRoot]) -> tuple[str, ...]:
    return tuple(f"{r.directory}/" for r in roots)


def path_to_module(rel: str, roots: Iterable[SourceRoot]) -> str | None:
    """scripts/a/__init__.py -> scripts.a; packages/x/src/pkg/b.py -> pkg.b; None outside the roots."""
    if not rel.endswith(".py"):
        return None
    for root in roots:
        if rel.startswith(f"{root.directory}/"):
            parts = [root.name, *rel[len(root.directory) + 1 : -len(".py")].split("/")]
            return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    return None


def module_stem(dotted: str, roots: Iterable[SourceRoot]) -> str:
    """The project-relative path of a dotted name without a suffix; a name outside the roots keeps its own segments."""
    head, _, tail = dotted.partition(".")
    for root in roots:
        if root.name == head:
            return f"{root.directory}/{tail.replace('.', '/')}" if tail else root.directory
    return dotted.replace(".", "/")


def import_bases(project_root: Path, roots: Iterable[SourceRoot]) -> list[str]:
    """The project root and every root's parent directory, in import-path order without repeats."""
    return list(dict.fromkeys([str(project_root), *(str(project_root / r.base) for r in roots)]))


def import_env(project_root: Path, roots: Iterable[SourceRoot], variable: str) -> dict[str, str]:
    """The environment with every root's parent directory first on `variable` (PYTHONPATH or MYPYPATH)."""
    env = dict(os.environ)
    env[variable] = os.pathsep.join([*import_bases(project_root, roots), *filter(None, [env.get(variable)])])
    return env


def tree_env(tree: Path) -> dict[str, str]:
    """The environment for a command run in another checkout of the project: that checkout's own package folders come
    first, because the shared .venv installs the packages of the checkout it was made in."""
    roots = [r for r in declared_source_roots(tree).roots if r.base != "."]
    env = dict(os.environ)
    if roots:
        env["PYTHONPATH"] = os.pathsep.join([*(str(tree / r.base) for r in roots), *filter(None, [env.get("PYTHONPATH")])])
    return env


def source_dirs(project_root: Path, skip: tuple[str, ...] = ()) -> tuple[str, ...]:
    return tuple(r.directory for r in require_source_roots(project_root) if r.directory not in skip)


def python_files(project_root: Path, skip: tuple[str, ...] = ()) -> list[Path]:
    return [p for d in source_dirs(project_root, skip) for p in sorted((project_root / d).glob("**/*.py"))]


def resolve_module(dotted: str, project_root: Path, roots: Iterable[SourceRoot]) -> Path | None:
    """The module file, else the package __init__.py, that a dotted name names on disk."""
    stem = module_stem(dotted, roots)
    return next((p for p in (project_root / f"{stem}.py", project_root / stem / "__init__.py") if p.is_file()), None)
