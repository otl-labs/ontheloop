"""A path role's location at a git ref (rec-6113): the ref's own role table, else the role's former path, else head's."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts.paths import ProjectPaths, current, role_rel
from scripts.paths.at_ref import candidates_at


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )


def role_rel_at_ref(root: Path, ref: str, name: str, project: ProjectPaths | None = None) -> str:
    """The role's project-relative path as `ref` kept it: the first candidate git finds there, else the first.

    `project` gives the instance folder and the fallback place; None means the running project.
    """

    def read(rel: str) -> str | None:
        shown = _git(root, "show", f"{ref}:{rel}")
        return shown.stdout if shown.returncode == 0 else None

    paths = project if project is not None else current()
    instance_rel = Path(paths.instance_root).resolve().relative_to(Path(paths.project_root).resolve()).as_posix()
    candidates = candidates_at(name, read, "" if instance_rel == "." else instance_rel, role_rel(name, paths), ref)
    for candidate in candidates:
        if _git(root, "cat-file", "-e", f"{ref}:{candidate.rstrip('/')}").returncode == 0:
            return candidate
    return candidates[0]
