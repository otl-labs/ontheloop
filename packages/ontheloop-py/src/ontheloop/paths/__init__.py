"""Where a project keeps its files: the path resolver's public names."""

from typing import TYPE_CHECKING

from ontheloop.paths.contracts import BadContractName, contract, contract_rel, contract_schema, contracts_dir
from ontheloop.paths.roles import PathRoleError, Role, UnknownRole, role, role_rel, role_table
from ontheloop.paths.roots import (
    ENV_VAR,
    ProjectPaths,
    ProjectRootNotFound,
    ReleaseFilesNotInstalled,
    current,
    release_root,
    resolve,
    use_project,
)
from ontheloop.paths.roots import files as _files

__all__ = [
    "BadContractName",
    "CONTRACTS_REL",
    "ENV_VAR",
    "PathRoleError",
    "ProjectPaths",
    "ProjectRootNotFound",
    "ReleaseFilesNotInstalled",
    "Role",
    "UnknownRole",
    "contract",
    "contract_rel",
    "contract_schema",
    "contracts_dir",
    "current",
    "release_root",
    "resolve",
    "role",
    "role_rel",
    "role_table",
    "use_project",
]

CONTRACTS_REL: str


def _lazy_attr(name: str) -> str:
    if name == "CONTRACTS_REL":
        return _files().contracts
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if not TYPE_CHECKING:
    __getattr__ = _lazy_attr
# timing trial, never merged
