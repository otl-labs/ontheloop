"""The data-lake bucket form of the verdict egress rules (PLAN-persona-run-staging-egress; rec-6171).

A row entry may lead with BUCKET_TOKEN, which resolves from the account-names registry (Decision 301 cl.4,
terraform/personal/account_names.tf data_lake_bucket_name for sandbox). Only the run and run-fallback rows may hold it.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from scripts.checks.iam_tf import _account_names
from scripts.checks.misc._persona_verdict_container import BUCKET_TOKEN, RUN_ROLES, VERDICT

REGISTRY = "terraform/personal/account_names.tf"
SHAPE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


def bucket_value(root: Path) -> tuple[str | None, list[str]]:
    """The sandbox data-lake bucket name from the registry under root, or a problem line (fail-closed)."""
    try:
        text = (root / REGISTRY).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, [f"{REGISTRY}: unreadable; the data-lake bucket host cannot be resolved"]
    value = _account_names.name_locals(text, "sandbox").get("data_lake_bucket_name")
    if not isinstance(value, str) or not SHAPE.match(value):
        return None, [f"{REGISTRY}: data_lake_bucket_name is missing or not a dotless bucket name"]
    return value, []


def _holds(entry: Any, bucket: str | None) -> bool:
    text = str(entry)
    return BUCKET_TOKEN in text or (bucket is not None and text.startswith(bucket + "."))


def token_placement_problems(data: dict[str, Any], bucket: str | None) -> list[str]:
    """The token or the resolved bucket host anywhere but the run and run-fallback rows, exemption lists included."""
    out: list[str] = []
    for rel, jobs in (data.get("jobs") or {}).items():
        for name, row in (jobs or {}).items():
            where = f"{rel}::{name}"
            if where not in RUN_ROLES and any(_holds(e, bucket) for e in row):
                out.append(f"{where}: the data-lake bucket host is allowed only in {VERDICT}'s run and run-fallback rows")
    for key in ("wildcard_residuals", "filter_supplied"):
        if any(_holds(e, bucket) for e in data.get(key) or []):
            out.append(f"{key}: must not hold the data-lake bucket host")
    return out


def filter_bucket_label(endpoint: str, bucket: str | None) -> str:
    """The endpoint with a leading label equal to the bucket replaced by BUCKET_TOKEN."""
    if bucket is not None and endpoint.startswith(bucket + "."):
        return BUCKET_TOKEN + endpoint[len(bucket) :]
    return endpoint
