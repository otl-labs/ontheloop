"""Facade for the path resolver (rec-5824); the logic lives in scripts.paths.roots."""

from scripts.paths.roots import (
    ENV_VAR,
    LEGACY_LAYOUT_MARKER,
    ProjectPaths,
    ProjectRootNotFound,
    current,
    resolve,
    use_project,
)

__all__ = [
    "ENV_VAR",
    "LEGACY_LAYOUT_MARKER",
    "ProjectPaths",
    "ProjectRootNotFound",
    "current",
    "resolve",
    "use_project",
]
