"""One path resolver for the release, project and runtime roots (rec-5824; release-boundary audit RB-01).

Core code asks this module where a project lives instead of deriving it from its own file location. The project root
comes from an explicit argument, then OTL_PROJECT_ROOT, then a walk up from the working directory to the first
directory holding the settings file (project-configuration.yaml files.project_file), never the bare folder (Decision
295 cl.3). A settings-file candidate whose folder holds __init__.py is a Python package, never a project (Decision 292
cl.6). Roles: release_root, project_root, project_file (the settings file), instance_root (the tracked folder holding
it) and runtime_root (files.local_root, each clone's ignored state).
Nothing here raises at import; resolve() fails loudly instead. Stdlib and PyYAML only: this package moves into
ontheloop unchanged (Decision 292 cl.5).

use_project is a ContextVar override: a thread started inside the block does not inherit it, so a test that spawns
threads or a pool passes the project root explicitly or sets OTL_PROJECT_ROOT instead.

Move-time change: in a wheel there is no release_root / CONTRACTS_REL, so the files key is read as package data
(Decision 292 cl.7), not from release_root / CONTRACTS_REL.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

ENV_VAR = "OTL_PROJECT_ROOT"
CONTRACTS_REL = "docs/contracts"
CONTRACT_REL = PurePosixPath(CONTRACTS_REL, "project-configuration.yaml").as_posix()
_RELEASE_ROOT = Path(__file__).resolve().parents[2]
_override: contextvars.ContextVar[Path | None] = contextvars.ContextVar("otl_project_root_override", default=None)


class ProjectRootNotFound(RuntimeError):
    """No project root could be resolved; the message names where the search ran and what it looked for."""


@dataclass(frozen=True)
class ProjectPaths:
    release_root: Path
    project_root: Path
    project_file: Path
    instance_root: Path
    runtime_root: Path
    source: str


@dataclass(frozen=True)
class _Files:
    project_file: str
    local_root: str


@functools.cache
def _files(release_root: Path) -> _Files:
    path = release_root / CONTRACT_REL
    try:
        body = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProjectRootNotFound(f"cannot read the files key from {path}: {exc}") from exc
    files = body.get("files") if isinstance(body, dict) else None
    values = {k: files.get(k) if isinstance(files, dict) else None for k in ("project_file", "local_root")}
    bad = [k for k, v in values.items() if not isinstance(v, str) or not v or PurePosixPath(v).is_absolute()]
    if bad:
        raise ProjectRootNotFound(f"{path}: files.{', files.'.join(bad)} missing or not a relative path")
    return _Files(str(values["project_file"]), str(values["local_root"]))


def _marker(directory: Path, files: _Files) -> bool:
    settings = directory / files.project_file
    return settings.is_file() and not (settings.parent / "__init__.py").exists()


def resolve(
    project_root: str | os.PathLike[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    release_root: Path | None = None,
) -> ProjectPaths:
    release = release_root or _RELEASE_ROOT
    files = _files(release)
    environ = os.environ if env is None else env
    explicit, source = (project_root, "argument") if project_root is not None else (environ.get(ENV_VAR) or None, "env")
    if explicit is not None:
        root = Path(explicit).resolve()
        if not _marker(root, files):
            raise ProjectRootNotFound(f"{source} project root {root} holds no {files.project_file}")
    else:
        start = Path(cwd if cwd is not None else Path.cwd()).resolve()
        for root in (start, *start.parents):
            if _marker(root, files):
                source = "marker"
                break
        else:
            raise ProjectRootNotFound(
                f"no project root at or above {start}: looked for {files.project_file}; pass a project root or set {ENV_VAR}"
            )
    settings = root / files.project_file
    return ProjectPaths(release, root, settings, settings.parent, root / files.local_root, source)


def release_root() -> Path:
    """The release root, resolving no project and reading nothing, for code that reads only shipped files.

    Read shipped contract files through scripts.paths.contract_schema, never by joining onto this. In a wheel there is
    no release_root / docs/contracts; this public name is redefined or retired at the package move (Decision 292 cl.7).
    """
    return _RELEASE_ROOT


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
