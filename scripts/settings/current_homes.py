"""This repository's current home for each setting (rec-5589's split): the one reader of role current_homes.

The registry (docs/contracts/project-configuration.yaml) says what a setting is; the file this module reads says where
this repository holds it today, keyed by the registry's row id. An entry is null when this repository does not use the
setting. Every failure is a SettingsError that names the file and key, never a value. Nothing here reads a file at
import. Stdlib, PyYAML and ontheloop.paths only, as the rest of the package.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ontheloop.paths import ProjectPaths, current, role
from scripts.settings.schema import SettingsError, parse_text

ROLE = "current_homes"
KEY = "current_homes"


def read_current_homes(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsError(f"{path.name}: cannot be read ({type(exc).__name__})") from None
    data, findings = parse_text(text, path.name)
    if findings:
        raise SettingsError(findings[0])
    if not isinstance(data, dict) or set(data) != {KEY} or not isinstance(data[KEY], dict) or not data[KEY]:
        raise SettingsError(f"{path.name}: must hold exactly one key, {KEY}, a non-empty mapping")
    for row_id, entry in data[KEY].items():
        if not isinstance(row_id, str) or not (entry is None or isinstance(entry, dict)):
            raise SettingsError(f"{path.name}: {KEY}.{row_id} must be null or a mapping keyed by a setting id")
    return data[KEY]


def load_current_homes(paths: ProjectPaths | None = None) -> dict[str, Any]:
    return read_current_homes(role(ROLE, paths if paths is not None else current()))


def current_home(row_id: str, paths: ProjectPaths | None = None) -> str:
    """The setting's current home; an unknown id, an unused setting or an entry with no home is a SettingsError."""
    homes = load_current_homes(paths)
    home = (homes.get(row_id) or {}).get("current_home")
    if not isinstance(home, str) or not home:
        raise SettingsError(f"{KEY}.{row_id}: names no current home")
    return home
