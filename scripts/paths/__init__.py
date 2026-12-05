"""Facade for the path resolver (rec-5824); the logic lives in scripts.paths.roots."""

from scripts.paths.contracts import BadContractName, contract, contract_rel, contract_schema, contracts_dir
from scripts.paths.roles import PathRoleError, Role, UnknownRole, role, role_rel, role_table
from scripts.paths.roots import (
    CONTRACTS_REL,
    ENV_VAR,
    ProjectPaths,
    ProjectRootNotFound,
    current,
    release_root,
    resolve,
    use_project,
)

__all__ = [
    "BadContractName",
    "CONTRACTS_REL",
    "ENV_VAR",
    "PathRoleError",
    "ProjectPaths",
    "ProjectRootNotFound",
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
