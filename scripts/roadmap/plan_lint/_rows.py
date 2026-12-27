"""Row loaders for plan_lint: derived_findings from the plan-obligations contract, frozen_companions from the project's own
file (path role plan_obligation_rows)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def load_frozen(rules_path: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Return (frozen_companions, error). Never raises; only an explicit [] means that the project has none."""
    try:
        data = yaml.safe_load(rules_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [], f"frozen_companions: could not read {rules_path}: {exc}"
    frozen = data.get("frozen_companions") if isinstance(data, dict) else None
    if not isinstance(frozen, list) or not all(isinstance(r, dict) for r in frozen):
        return [], f"frozen_companions: {rules_path} holds no list of mappings under that key ([] when the project has none)"
    return frozen, None


def load_rows(contract_path: Path) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Return (derived_findings rows by id, error). Never raises; a missing or malformed section yields an error."""
    try:
        data = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return {}, f"derived_findings: could not read {contract_path}: {exc}"
    section = data.get("derived_findings") if isinstance(data, dict) else None
    rows = section.get("rows") if isinstance(section, dict) else None
    if not isinstance(rows, dict) or not rows:
        return {}, f"derived_findings: {contract_path} has no non-empty derived_findings.rows mapping"
    bad = sorted(str(k) for k, v in rows.items() if not isinstance(v, dict) or not isinstance(v.get("gating"), bool))
    if bad:
        return {}, f"derived_findings: rows without a boolean gating flag: {', '.join(bad)}"
    return dict(rows), None
