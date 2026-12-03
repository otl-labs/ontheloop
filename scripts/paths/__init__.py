"""Facade for the path resolver (rec-5824); the logic lives in scripts.paths.roots."""

from scripts.paths.roles import PathRoleError, Role, UnknownRole, role, role_table
from scripts.paths.roots import (
    ENV_VAR,
    ProjectPaths,
    ProjectRootNotFound,
    current,
    resolve,
    use_project,
)

__all__ = [
    "ENV_VAR",
    "PathRoleError",
    "ProjectPaths",
    "ProjectRootNotFound",
    "Role",
    "UnknownRole",
    "current",
    "resolve",
    "role",
    "role_table",
    "use_project",
]
