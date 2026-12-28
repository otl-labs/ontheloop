"""Shared AWS profile resolution for boto3.Session(profile_name=...).

Centralises the choice between a named ~/.aws/config profile (local and
Claude-Code-on-the-web development) and the boto3 default credential chain
(AWS Lambda execution role; GitHub-hosted CI runners using OIDC, which export
AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN into the
environment).

A named profile does not exist on a hosted runner or inside Lambda, so forcing
one raises botocore ProfileNotFound. Returning None lets boto3 fall through to
the ambient credentials in those environments while preserving the named-profile
behaviour for local and web development.

An agent environment's host may also export placeholder environment credentials that its egress proxy replaces
(Decision 256). Those are not usable as they stand, so a named profile that carries its own credential_process in the
shared config file still wins over them; a CI runner or Lambda has no such profile.

The name is an explicit argument, then AWS_PROFILE, then the project setting clouds.aws.profile (Decision 315). A caller
that never honours AWS_PROFILE uses pinned_profile().
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path

SETTING_KEY = "clouds.aws.profile"


class _FromSetting:
    """The type of the default that means: read the setting."""


_FROM_SETTING = _FromSetting()


class AdminProfileRefused(ValueError):
    """A settings layer names an admin profile: an admin name is only ever the session's own AWS_PROFILE or argument."""


class ProfileUnavailable(ValueError):
    """A pinned caller has no configured profile and no environment credentials to fall back on."""


def admin_profile_names() -> list[str]:
    """The profile names docs/contracts/protected-actions.yaml gate.admin_profiles lists; loud when it cannot be read."""
    import yaml  # noqa: PLC0415

    from scripts.paths import contract_schema  # noqa: PLC0415

    body = yaml.safe_load(contract_schema("protected-actions.yaml").read_text(encoding="utf-8"))
    gate = body.get("gate") if isinstance(body, dict) else None
    names = gate.get("admin_profiles") if isinstance(gate, dict) else None
    if not isinstance(names, list) or not names:
        raise ValueError("protected-actions.yaml gate.admin_profiles is missing or not a non-empty list")
    return [str(name) for name in names]


def configured_profile() -> str | None:
    """The profile name in the clouds.aws.profile setting, or None when no layer holds a value.

    Raises AdminProfileRefused for an admin name, and lets the settings loader's own errors propagate.
    """
    from scripts.settings import SettingsError, load  # noqa: PLC0415

    settings = load()
    try:
        resolved = settings.get(SETTING_KEY)
    except SettingsError:
        return None
    name = str(resolved.value).strip() if resolved.value is not None else ""
    if not name:
        return None
    if name in admin_profile_names():
        raise AdminProfileRefused(f"{SETTING_KEY} from the {resolved.layer} layer names an admin profile")
    return name


def _setting_or_none_under_env_credentials() -> str | None:
    """configured_profile(), except that an unreadable project is None where environment credentials can serve."""
    from scripts.paths import ProjectRootNotFound  # noqa: PLC0415
    from scripts.settings import SettingsError  # noqa: PLC0415

    try:
        return configured_profile()
    except (SettingsError, ProjectRootNotFound):
        if os.environ.get("AWS_ACCESS_KEY_ID"):
            return None
        raise


def _self_sufficient_profile(name: str) -> bool:
    """True when the shared config file defines *name* with a credential_process; any read error counts as absent."""
    path = os.environ.get("AWS_CONFIG_FILE") or str(Path(os.environ.get("HOME", "~")).expanduser() / ".aws" / "config")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return False
    section = "default" if name == "default" else f"profile {name}"
    return parser.has_option(section, "credential_process")


def resolve_aws_profile(explicit: str | None = None, default: str | _FromSetting | None = _FROM_SETTING) -> str | None:
    """Return the profile name for boto3.Session(profile_name=...), or None for the default chain.

    Returns None when running in AWS Lambda (AWS_LAMBDA_FUNCTION_NAME set). The name is the explicit override, then
    AWS_PROFILE, then the configured profile; a given default (None included) is used instead of the setting. With
    environment credentials present (AWS_ACCESS_KEY_ID set: a CI runner's OIDC keys, or an agent host's proxy
    placeholders) the name is returned only when the shared config file defines it with a credential_process, else
    None, so a stray override cannot reintroduce ProfileNotFound on a hosted runner.
    """
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return None
    name = explicit or os.environ.get("AWS_PROFILE")
    if not name:
        name = _setting_or_none_under_env_credentials() if isinstance(default, _FromSetting) else default
    if os.environ.get("AWS_ACCESS_KEY_ID"):
        return name if name and _self_sufficient_profile(name) else None
    return name


def pinned_profile() -> str | None:
    """The configured profile for a caller that never honours AWS_PROFILE (turn capture, Decision 315 clause 2).

    None in Lambda, and under environment credentials when nothing usable is configured. Without environment
    credentials an unset setting raises ProfileUnavailable.
    """
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return None
    name = _setting_or_none_under_env_credentials()
    if name is not None:
        return resolve_aws_profile(name)
    if os.environ.get("AWS_ACCESS_KEY_ID"):
        return None
    raise ProfileUnavailable(f"{SETTING_KEY} is not set")
