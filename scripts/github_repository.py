"""The active project's GitHub repository, as owner/name: an argument, then GITHUB_REPOSITORY, then the project's setting.

GitHub Actions sets GITHUB_REPOSITORY, so a job follows the repository it runs in. Everywhere else the name is the
project setting ports.change_surface.github.repository. RepositoryUnknown when neither gives a well-formed name: no
repository is ever assumed. scripts/repo_identity.py holds the environment half for the two modules that may import no
more than that.
"""

from __future__ import annotations

from scripts.repo_identity import VARIABLE, RepositoryUnknown, from_environment, is_full_name

SETTING_KEY = "ports.change_surface.github.repository"

__all__ = ["SETTING_KEY", "RepositoryUnknown", "find", "full_name", "owner_and_name", "resolve"]


def _configured() -> str:
    from ontheloop.paths import ProjectRootNotFound, ReleaseFilesNotInstalled  # noqa: PLC0415
    from scripts.settings import SettingsError, load  # noqa: PLC0415

    try:
        value = load().get(SETTING_KEY).value
    except (SettingsError, ProjectRootNotFound, ReleaseFilesNotInstalled) as exc:
        raise RepositoryUnknown(f"the repository's GitHub name is unknown: {VARIABLE} names none, and {exc}") from exc
    name = str(value).strip()
    if not is_full_name(name):
        raise RepositoryUnknown(f"the repository's GitHub name is unknown: {SETTING_KEY} is not an owner/name")
    return name


def full_name() -> str:
    return from_environment() or _configured()


def find() -> str | None:
    """full_name(), or None where nothing names the repository: for a caller whose callee reports that itself."""
    try:
        return full_name()
    except RepositoryUnknown:
        return None


def owner_and_name() -> tuple[str, str]:
    owner, name = full_name().split("/")
    return owner, name


def resolve(owner: str | None, repo: str | None) -> tuple[str, str]:
    """Fill only the missing parts; explicit arguments win, and with both given nothing is looked up."""
    if owner and repo:
        return owner, repo
    found_owner, found_name = owner_and_name()
    return owner or found_owner, repo or found_name
