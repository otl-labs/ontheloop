"""Rule (g) of validate_project_configuration: this repository's current home for each setting (rec-5589's split).

Reads role current_homes through scripts/settings/current_homes.py and joins it to the registry by setting id: the two
id sets are equal, each entry has the declared shape, its owning item resolves and a resolved entry names its row's home.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from scripts.checks.contracts.validate_ports_contract import _resolves
from scripts.decisions.ids import DEC_ID_TEXT
from scripts.paths import PathRoleError, ProjectRootNotFound, resolve
from scripts.paths.roots import TABLES_REL
from scripts.settings import SettingsError
from scripts.settings.current_homes import load_current_homes


class CurrentHome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_home: str | None
    note: str | None = None
    status: Literal["open", "resolved", "accepted"]
    owning_item: str

    @model_validator(mode="after")
    def _shape(self) -> "CurrentHome":
        if self.current_home is None and not (self.note and self.note.strip()):
            raise ValueError("current_home null needs a non-empty note")
        if self.status == "accepted" and not re.match(rf"^{DEC_ID_TEXT}$", self.owning_item):
            raise ValueError("accepted status needs a dec-NNN owning_item")
        return self


class _Row(Protocol):
    id: str
    kind: str


def read_homes(root: Path, ids: Collection[str]) -> tuple[dict[str, CurrentHome | None], list[str]]:
    """Every entry that loads, plus one finding per unreadable file, bad entry, orphan id and missing id."""
    try:
        raw = load_current_homes(resolve(root, tables=root / TABLES_REL))
    except (SettingsError, PathRoleError, ProjectRootNotFound) as exc:
        return {}, [f"current homes: {exc}"]
    out = [f"current home {i}: names no setting of the registry" for i in sorted(raw.keys() - set(ids))]
    out += [f"setting {i}: has no current_homes entry (null when unused)" for i in sorted(set(ids) - raw.keys())]
    homes: dict[str, CurrentHome | None] = {}
    for row_id, entry in raw.items():
        try:
            homes[row_id] = None if entry is None else CurrentHome.model_validate(entry)
        except ValidationError as exc:
            out += [f"current home {row_id}: {'.'.join(map(str, e['loc'])) or 'entry'}: {e['msg']}" for e in exc.errors()]
    return homes, out


def check_homes(
    rows: Iterable[_Row],
    homes: Mapping[str, CurrentHome | None],
    expected: Mapping[str, str | None],
    items: dict[str, set[str]],
    decs: set[int],
    grammar: re.Pattern[str],
) -> list[str]:
    """expected: each row id's local home path, or None when its local home is not a repository file."""
    out: list[str] = []
    for row in rows:
        entry = homes.get(row.id)
        if entry is None:
            continue
        if not _resolves(entry.owning_item, items, decs, grammar):
            out.append(f"setting {row.id}: current home owning_item {entry.owning_item!r} does not resolve")
        if entry.status != "resolved":
            continue
        home = expected[row.id]
        if row.kind in ("secret", "private"):
            if entry.current_home is not None:
                out.append(f"setting {row.id}: resolved secret/private row needs a null current_home")
        elif home is not None and entry.current_home != home:
            out.append(f"setting {row.id}: resolved row's current_home does not match its local home {home!r}")
    return out
