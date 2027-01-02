"""One path resolver for the release, project and runtime roots (rec-5824; release-boundary audit RB-01).

Core code asks this module where a project lives instead of deriving it from its own file location. The project root
comes from an explicit argument, then OTL_PROJECT_ROOT, then a walk up from the working directory to the first
directory holding the settings file (files.yaml files.project_file), never the bare folder (Decision
295 cl.3). A settings-file candidate whose folder holds __init__.py is a Python package, never a project (Decision 292
cl.6). Roles: release_root, project_root, project_file (the settings file), instance_root (the tracked folder holding
it) and runtime_root (files.yaml files.local_root, each clone's ignored state).
Nothing here raises at import; resolve() fails loudly instead. Stdlib and PyYAML only.

use_project is a ContextVar override: a thread started inside the block does not inherit it, so a test that spawns
threads or a pool passes the project root explicitly or sets OTL_PROJECT_ROOT instead.

The package's own tables, files.yaml here and roles.yaml in ontheloop.paths.roles, are package data beside this module
(Decision 292 cl.7): table_source finds them through importlib.resources, so they load from a wheel or a zip. A caller
that checks another tree's tables passes their folder as tables.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import importlib.resources
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import yaml

ENV_VAR = "OTL_PROJECT_ROOT"
# Both are read from files.yaml on first use (_lazy_attr), so importing this module reads nothing.
CONTRACTS_REL: str
CONTRACT_REL: str
# Where the package's own repository keeps these tables; a project that installed the package has no such folder.
TABLES_REL = "packages/ontheloop-py/src/ontheloop/paths"
FILES_REL = PurePosixPath(TABLES_REL, "files.yaml").as_posix()
_PACKAGE = __name__.rpartition(".")[0]
_override: contextvars.ContextVar[Path | None] = contextvars.ContextVar("otl_project_root_override", default=None)


def _checkout() -> Path | None:
    """The repository this module runs from the source tree of, or None for an installed package."""
    here = Path(__file__).resolve()
    levels = len(PurePosixPath(TABLES_REL).parts)
    return here.parents[levels] if here.parent.as_posix().endswith(f"/{TABLES_REL}") else None


_CHECKOUT = _checkout()


class ProjectRootNotFound(RuntimeError):
    """No project root could be resolved; the message names where the search ran and what it looked for."""


class ReleaseFilesNotInstalled(RuntimeError):
    """A shipped file that is not package data yet was asked for outside a checkout of the package's repository."""


@dataclass(frozen=True)
class ProjectPaths:
    release_root: Path | None
    project_root: Path
    project_file: Path
    instance_root: Path
    runtime_root: Path
    source: str
    tables: Path | None = None


@dataclass(frozen=True)
class Files:
    project_file: str
    local_root: str
    contracts: str


def table_source(name: str, tables: Path | None = None) -> Traversable:
    """One of the package's own data tables, or the same table under another tree's folder."""
    return (tables if tables is not None else importlib.resources.files(_PACKAGE)) / name


@functools.cache
def files(tables: Path | None = None) -> Files:
    source = table_source("files.yaml", tables)
    try:
        body = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProjectRootNotFound(f"cannot read the files table {source}: {exc}") from exc
    top = body if isinstance(body, dict) else {}
    found = top.get("files")
    values = {f"files.{k}": found.get(k) if isinstance(found, dict) else None for k in ("project_file", "local_root")}
    values["contracts"] = top.get("contracts")
    bad = [k for k, v in values.items() if not isinstance(v, str) or not v or PurePosixPath(v).is_absolute()]
    if bad:
        raise ProjectRootNotFound(f"{source}: {', '.join(bad)} missing or not a relative path")
    return Files(*map(str, values.values()))


def _lazy_attr(name: str) -> str:
    if name == "CONTRACTS_REL":
        return files().contracts
    if name == "CONTRACT_REL":
        return PurePosixPath(files().contracts, "project-configuration.yaml").as_posix()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if not TYPE_CHECKING:
    __getattr__ = _lazy_attr


def _marker(directory: Path, files: Files) -> bool:
    settings = directory / files.project_file
    return settings.is_file() and not (settings.parent / "__init__.py").exists()


def resolve(
    project_root: str | os.PathLike[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    release_root: Path | None = None,
    tables: Path | None = None,
) -> ProjectPaths:
    release = release_root or _CHECKOUT
    names = files(tables)
    environ = os.environ if env is None else env
    explicit, source = (project_root, "argument") if project_root is not None else (environ.get(ENV_VAR) or None, "env")
    if explicit is not None:
        root = Path(explicit).resolve()
        if not _marker(root, names):
            raise ProjectRootNotFound(f"{source} project root {root} holds no {names.project_file}")
    else:
        start = Path(cwd if cwd is not None else Path.cwd()).resolve()
        for root in (start, *start.parents):
            if _marker(root, names):
                source = "marker"
                break
        else:
            raise ProjectRootNotFound(
                f"no project root at or above {start}: looked for {names.project_file}; pass a project root or set {ENV_VAR}"
            )
    settings = root / names.project_file
    return ProjectPaths(release, root, settings, settings.parent, root / names.local_root, source, tables)


def release_root(paths: ProjectPaths | None = None) -> Path:
    """The folder holding shipped files that are not package data yet, resolving no project and reading nothing.

    For the settings schema, the release roles and shipped skill files only; code that means the checkout it runs on
    asks current().project_root. Read shipped contracts through ontheloop.paths.contract_schema, never by joining onto
    this. An installed package has no such folder and raises; the name goes once each of those files is package data
    (Decision 292 cl.7).
    """
    found = paths.release_root if paths is not None else _CHECKOUT
    if found is None:
        raise ReleaseFilesNotInstalled("this file ships with a checkout of the repository only, not yet with the package")
    return found


def current(*, env: Mapping[str, str] | None = None) -> ProjectPaths:
    """The active project: use_project's, or the one resolve() finds; env stands in for os.environ, as in resolve()."""
    return resolve(_override.get(), env=env)


@contextlib.contextmanager
def use_project(root: str | os.PathLike[str]) -> Iterator[ProjectPaths]:
    paths = resolve(root)
    token = _override.set(paths.project_root)
    try:
        yield paths
    finally:
        _override.reset(token)
