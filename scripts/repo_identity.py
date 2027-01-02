"""The repository's GitHub name as GitHub Actions gives it: GITHUB_REPOSITORY, when it is a well-formed owner/name.

The environment half of scripts/github_repository.py, which adds the project's own setting and is what other code calls.
Two modules stay on this one: the approved-text adapter, whose import closure is code-owned, and the CI RCA watchdog,
whose workflows install PyYAML alone. Stdlib only, and no name of any repository is written here.
"""

from __future__ import annotations

import os

VARIABLE = "GITHUB_REPOSITORY"


class RepositoryUnknown(ValueError):
    """Nothing names the repository on GitHub. Raised when a caller asks, never at import."""


def is_full_name(value: str) -> bool:
    """True when *value* is exactly owner/name with both parts non-empty."""
    parts = value.split("/")
    return len(parts) == 2 and all(parts)


def from_environment() -> str | None:
    """GITHUB_REPOSITORY, stripped, or None when it is unset or not owner/name."""
    value = os.environ.get(VARIABLE, "").strip()
    return value if is_full_name(value) else None


def full_name() -> str:
    """from_environment(), or RepositoryUnknown."""
    found = from_environment()
    if found is None:
        raise RepositoryUnknown(f"the repository's GitHub name is unknown: {VARIABLE} is not an owner/name")
    return found
