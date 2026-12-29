"""Who owns a staged row rule, and until when: the one reader of role exemption_owners.

A rule that a contract declares and the writer cannot apply yet carries an exemption. A contract that ships states only the
exemption's class and reason, because the rec that removes it is this repository's own. That owner, and the review date of
a temporary exemption, are rows of the role's file: {table: {column: {kind: {owner, review_by}}}}. owned_intents()
and exemption() put the two together again, and every reader of an exemption's owner or date goes through them. No file means
no rows. An exemption without an owner in either place is left as it is, so the rule grammar refuses it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import role_rel

ROLE = "exemption_owners"
OWNED_CLASSES = ("cross_row", "temporary")
ROW_KEYS = {"owner", "review_by"}


class ExemptionOwnersError(ValueError):
    """The owners file cannot be read, or a row of it does not fit the exemption it names."""


def _children(rel: str, where: str, node: Any) -> Mapping[str, Any]:
    if not isinstance(node, dict) or not node or not all(isinstance(key, str) for key in node):
        raise ExemptionOwnersError(f"{rel}: {where} must be a non-empty mapping with string keys")
    return node


def load_owners(root: Path) -> dict[str, Any]:
    rel = role_rel(ROLE)
    path = root / rel
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ExemptionOwnersError(f"could not read {rel}: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"owners"} or not isinstance(data["owners"], dict):
        raise ExemptionOwnersError(f"{rel}: must hold one mapping, owners")
    for table, columns in data["owners"].items():
        for column, kinds in _children(rel, f"owners.{table}", columns).items():
            for kind, row in _children(rel, f"owners.{table}.{column}", kinds).items():
                where = f"owners.{table}.{column}.{kind}"
                if not set(_children(rel, where, row)) <= ROW_KEYS or "owner" not in row:
                    raise ExemptionOwnersError(f"{rel}: {where} must hold an owner and, at most, a review_by")
    return data["owners"]


def exemption(table: str, column: str, kind: str, why: Any, owners: Mapping[str, Any]) -> Any:
    """The contract's exemption with the owner and date its row names; a contract that states either has no row."""
    row = ((owners.get(table) or {}).get(column) or {}).get(kind)
    if row is None:
        return why
    where = f"{role_rel(ROLE)}: owners.{table}.{column}.{kind}"
    if not isinstance(why, dict) or why.get("class") not in OWNED_CLASSES:
        raise ExemptionOwnersError(f"{where} is only for an exemption of class {' or '.join(OWNED_CLASSES)}")
    if ROW_KEYS & set(why):
        raise ExemptionOwnersError(f"{where} repeats what the contract states; keep the owner and the date in one place")
    return {**why, **row}


def owned_intents(table: str, intents: Mapping[str, dict[str, Any]], owners: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Every column's rules with its exemptions joined; a row whose exemption the contract does not declare is refused."""
    out = dict(intents)
    for column, kinds in (owners.get(table) or {}).items():
        declared = (intents.get(column) or {}).get("write_time_exemptions") or {}
        stray = sorted(set(kinds) - set(declared))
        if stray:
            raise ExemptionOwnersError(f"{role_rel(ROLE)}: owners.{table}.{column} names {stray}, which the contract does not")
        joined = {kind: exemption(table, column, kind, why, owners) for kind, why in declared.items()}
        out[column] = {**intents[column], "write_time_exemptions": joined}
    return out


def stray_tables(root: Path, tables: list[str]) -> list[str]:
    """One error for each table the file names that is not one of *tables*, whose contracts the caller checks, or the one
    error of a file that cannot be read."""
    rel = role_rel(ROLE)
    try:
        named = set(load_owners(root))
    except ExemptionOwnersError as exc:
        return [str(exc)]
    return [f"{rel}: owners.{t} names no table with rules to own" for t in sorted(named - set(tables))]


def finding(error: Exception) -> str:
    """What went wrong reading one table: an owners file error under its own name, anything else as the contract's."""
    return str(error) if isinstance(error, ExemptionOwnersError) else f"contract unreadable: {error}"
