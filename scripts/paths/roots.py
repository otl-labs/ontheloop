"""One path resolver for the release, project and runtime roots (rec-5824; release-boundary audit RB-01).

Core code asks this module where a project lives instead of deriving it from its own file location. The project root
comes from an explicit argument, then OTL_PROJECT_ROOT, then a walk up from the working directory to the first
directory holding the settings file (project-configuration.yaml files.project_file) or, until rec-5579 creates this
repository's ontheloop/ root, this source tree's own layout marker (LEGACY_LAYOUT_MARKER, source legacy_layout). A
settings-file candidate whose folder holds __init__.py is a Python package, never a project (Decision 292 cl.6).
Nothing here raises at import; resolve() fails loudly instead. Stdlib and PyYAML only: this package moves into
ontheloop unchanged (Decision 292 cl.5).

use_project is a ContextVar override: a thread started inside the block does not inherit it, so a test that spawns
threads or a pool passes the project root explicitly or sets OTL_PROJECT_ROOT instead.

Move-time change: in a wheel there is no release_root/docs/contracts, so the files key is read as package data
(Decision 292 cl.7), not from release_root/docs/contracts.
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
CONTRACT_REL = "docs/contracts/project-configuration.yaml"
LEGACY_LAYOUT_MARKER = CONTRACT_REL
_RELEASE_ROOT = Path(__file__).resolve().parents[2]
_override: contextvars.ContextVar[Path | None] = contextvars.ContextVar("otl_project_root_override", default=None)


class ProjectRootNotFound(RuntimeError):
    """No project root could be resolved; the message names where the search ran and what it looked for."""


@dataclass(frozen=True)
class ProjectPaths:
    release_root: Path
    project_root: Path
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


def _marker(directory: Path, files: _Files) -> str | None:
    settings = directory / files.project_file
    if settings.is_file() and not (settings.parent / "__init__.py").exists():
        return "marker"
    if (directory / LEGACY_LAYOUT_MARKER).is_file():
        return "legacy_layout"
    return None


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
        if _marker(root, files) is None:
            raise ProjectRootNotFound(
                f"{source} project root {root} holds neither {files.project_file} nor {LEGACY_LAYOUT_MARKER}"
            )
    else:
        start = Path(cwd if cwd is not None else Path.cwd()).resolve()
        for root in (start, *start.parents):
            if (found := _marker(root, files)) is not None:
                source = found
                break
        else:
            raise ProjectRootNotFound(
                f"no project root at or above {start}: looked for {files.project_file} (or {LEGACY_LAYOUT_MARKER}); "
                f"pass a project root or set {ENV_VAR}"
            )
    return ProjectPaths(release, root, root / files.local_root, source)


def current() -> ProjectPaths:
    override = _override.get()
    return resolve(override) if override is not None else resolve()


@contextlib.contextmanager
def use_project(root: str | os.PathLike[str]) -> Iterator[ProjectPaths]:
    paths = resolve(root)
    token = _override.set(paths.project_root)
    try:
        yield paths
    finally:
        _override.reset(token)
