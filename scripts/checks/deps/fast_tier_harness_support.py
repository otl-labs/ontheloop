"""What the local fast-tier environment is built from, and its fingerprint."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from scripts.checks.deps.package_install import EXTRAS, PACKAGE
from scripts.paths import role_rel

REQUIREMENT_ROLES = ("requirements_fast", "requirements_dev")


def requirement_rels() -> tuple[str, ...]:
    return tuple(role_rel(role) for role in REQUIREMENT_ROLES)


def package_args(repo_root: Path) -> list[str]:
    """The editable install of this repository's own package, as the CI jobs do it; none where it is not built from source."""
    return ["-e", f"{repo_root / PACKAGE}{EXTRAS}"] if (repo_root / PACKAGE / "pyproject.toml").is_file() else []


class HarnessError(RuntimeError):
    """A fail-loud corpus or execution error."""


def _required_file(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise HarnessError(f"required fast-tier environment input is unavailable: {path}: {exc}") from exc


def environment_fingerprint(repo_root: Path) -> str:
    digest = hashlib.sha256(f"{sys.version_info[:3]}\n".encode())
    for name in requirement_rels():
        digest.update(name.encode())
        digest.update(b"\0")
        digest.update(_required_file(repo_root / name))
        digest.update(b"\0")
    if package_args(repo_root):
        # An editable install names one checkout, so the cached environment belongs to that checkout.
        digest.update(f"{repo_root.resolve()}\0".encode())
        digest.update(_required_file(repo_root / PACKAGE / "pyproject.toml"))
    return digest.hexdigest()
