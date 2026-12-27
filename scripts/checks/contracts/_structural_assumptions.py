"""Reader and rules for docs/contracts/structural-assumptions.yaml (Decision 211, split from ports.yaml, Decision 275 cl.3).

The one loader every reader uses, and the sibling's rules: body schema, SA-NN ids unique by number, owning_item and
location resolution, semantics keys naming a field, the ambient trigger, and a byte limit on every row.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Literal

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from scripts.decisions.ids import decision_number
from scripts.paths import contract_rel, current

_CONTRACT_REL = contract_rel("structural-assumptions.yaml")
MOVED_IDS = frozenset(f"SA-{n:02d}" for n in range(1, 18))
ROW_MAX_BYTES = 800
MOVED_CEILINGS = {
    **dict.fromkeys(MOVED_IDS, ROW_MAX_BYTES),
    "SA-02": 3523,
    "SA-04": 803,
    "SA-08": 864,
    "SA-15": 834,
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StructuralAssumption(_Strict):
    id: str
    assumption: str
    location: str
    status: Literal["open", "accepted", "resolved"]
    owning_item: str
    paths: list[str] | None = None

    @model_validator(mode="after")
    def _shape(self) -> "StructuralAssumption":
        for entry in self.paths or []:
            if not entry or entry.startswith("/") or any(c.isspace() or c in "*?[\\" for c in entry):
                raise ValueError(f"structural assumption {self.id}: paths entry {entry!r} is not a plain repository path")
            if ".." in entry.split("/"):
                raise ValueError(f"structural assumption {self.id}: paths entry {entry!r} has a .. segment")
        if self.paths is not None and len(set(self.paths)) != len(self.paths):
            raise ValueError(f"structural assumption {self.id}: duplicate paths entry")
        if not re.match(r"^SA-\d{2,}$", self.id):
            raise ValueError(f"structural assumption id {self.id!r} must match SA-NN")
        if not self.assumption.strip():
            raise ValueError(f"structural assumption {self.id} has a blank assumption")
        return self


class SiblingBody(_Strict):
    contract: dict[str, Any]
    amendment_log: list[Any]
    semantics: dict[str, str]
    ambient_trigger: str
    row_limit: Any = None
    structural_assumptions: list[StructuralAssumption]


def _load_raw(root: Path | None) -> dict[str, Any]:
    base = root if root is not None else current().project_root
    return yaml.safe_load((base / _CONTRACT_REL).read_text(encoding="utf-8"))


def load_structural_assumptions(root: Path | None = None) -> list[dict[str, Any]]:
    """Return the sibling's structural_assumptions rows as parsed dicts, in file order."""
    return list(_load_raw(root)["structural_assumptions"])


def row_bytes(row: dict[str, Any]) -> int:
    return len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _limit_findings(raw: dict[str, Any], ids: list[str]) -> list[str]:
    findings: list[str] = []
    limit = raw.get("row_limit")
    max_bytes = limit.get("max_bytes") if isinstance(limit, dict) else None
    effective = ROW_MAX_BYTES
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
        findings.append(f"row_limit.max_bytes {max_bytes!r} is missing, not an int or not positive")
    elif max_bytes > ROW_MAX_BYTES:
        findings.append(f"row_limit.max_bytes {max_bytes} is above the pinned ceiling {ROW_MAX_BYTES}")
    else:
        effective = max_bytes
    numbers = [int(i[3:]) for i in ids if re.match(r"^SA-\d+$", i)]
    if len(set(numbers)) != len(numbers):
        findings.append("two structural assumption ids share a number")
    for row in raw.get("structural_assumptions") or []:
        rid, size = str(row.get("id")), row_bytes(row)
        ceiling = MOVED_CEILINGS[rid] if rid in MOVED_IDS else effective
        if size > ceiling:
            findings.append(f"structural assumption {rid}: {size} B is over its {ceiling} B row limit")
    return findings


def check_structural_assumptions(
    root: Path, resolves: Callable[[str], bool], grammar: re.Pattern[str] | None = None
) -> list[str]:
    """Return findings for the sibling contract; load and schema errors propagate to the caller."""
    raw = _load_raw(root)
    body = SiblingBody.model_validate(raw)
    rows = body.structural_assumptions
    ids = [r.id for r in rows]
    findings: list[str] = []
    if len(set(ids)) != len(ids):
        findings.append("duplicate structural assumption ids")
    for row in rows:
        if not resolves(row.owning_item):
            findings.append(f"structural assumption {row.id}: owning_item {row.owning_item!r} does not resolve")
        loc = row.location
        if not (root / loc).exists() and not (decision_number(loc, grammar=grammar) is not None and resolves(loc)):
            findings.append(
                f"structural assumption {row.id}: location {loc!r} is neither an existing path nor a resolvable dec id"
            )
    fields = set(SiblingBody.model_fields) | set(StructuralAssumption.model_fields)
    findings += [f"semantics key {k!r} names no field" for k in body.semantics if k not in fields]
    trigger = root / body.ambient_trigger
    if not trigger.is_file() or _CONTRACT_REL not in trigger.read_text(encoding="utf-8"):
        findings.append(f"ambient_trigger {body.ambient_trigger!r} does not exist or no longer names {_CONTRACT_REL}")
    findings += _limit_findings(raw, ids)
    return findings
