"""The contract seam (rec-5941): every read of a contract file goes through one accessor.

contract(name) is a contract's rows (this repository's instance data), contract_schema(name) its schema half (the
shipped part, Decision 292 cl.7), contracts_dir() the directory for code that lists or globs. Today both names resolve
to the same file; rec-5589, which splits schema from instance data, changes only this module. In a wheel
contract_schema becomes an importlib.resources read of package data, never release_root arithmetic.
Nothing here raises at import. Stdlib and ontheloop.paths only.
"""

from __future__ import annotations

from importlib.resources.abc import Traversable
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from ontheloop.paths.roles import PathRoleError, bad_path
from ontheloop.paths.roots import ProjectPaths, _lazy_attr, current, files, release_root

CONTRACTS_REL: str  # served by _lazy_attr, for importers that take it from this module

if not TYPE_CHECKING:
    __getattr__ = _lazy_attr


class BadContractName(PathRoleError):
    """A contract name is not a relative file path under the contracts directory."""


def _checked(name: str) -> str:
    problem = bad_path(name)
    if problem is None and name.endswith("/"):
        problem = "must name a file, not a directory"
    if problem:
        raise BadContractName(f"contract name {name!r} {problem}")
    return name


def contracts_dir(paths: ProjectPaths | None = None) -> Path:
    active = paths if paths is not None else current()
    return active.project_root / files().contracts


def contract(name: str, paths: ProjectPaths | None = None) -> Path:
    return contracts_dir(paths) / _checked(name)


def contract_rel(name: str) -> str:
    """A contract's path relative to the project root, for git arguments run at cwd = the project root (SA-19)."""
    return PurePosixPath(files().contracts, _checked(name)).as_posix()


def contract_schema(name: str, paths: ProjectPaths | None = None) -> Traversable:
    return release_root(paths) / files().contracts / _checked(name)
