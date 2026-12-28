"""The ops-verbs transport switch, read through the settings loader (rec-6302; Decision 224 cl.3).

Setting ports.ops_verbs.function_url.transport (project-configuration.yaml): function_url or execute_api. A flag, the
OTL_OPS_VERBS_TRANSPORT variable, the clone file or the built-in default resolves it, in that order.

Packaging guard, inside the function_url adapter and never a selection by compute host (Decision 212 cl.3): a bundle that
ships without scripts.settings (today the data-pipeline zip) reads nothing and answers function_url, the constant a test
holds equal to the row's defaults.cloud (Decision 301 cl.4). Any other import error propagates. Nothing is read at import.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

TRANSPORT_ENV = "OTL_OPS_VERBS_TRANSPORT"
TRANSPORT_SETTING = "ports.ops_verbs.function_url.transport"

_CACHE: dict[str | None, bool] = {}


def _resolve(env: Any, root: Path | None) -> bool:
    try:
        from scripts.settings import SettingsError, load
    except ModuleNotFoundError as exc:
        if exc.name == "scripts" or (exc.name or "").startswith("scripts.settings"):
            return False
        raise
    from scripts.paths import release_root

    try:
        value = load(project_root=root if root is not None else release_root(), env=env).get(TRANSPORT_SETTING).value
    except SettingsError as exc:
        raw = env[TRANSPORT_ENV] if TRANSPORT_ENV in env else None
        raise ValueError(f"{TRANSPORT_ENV} must be 'execute_api' or 'function_url' (or unset); got {raw!r}: {exc}") from exc
    return value == "execute_api"


def api_transport(env: Any = os.environ, root: Path | None = None) -> bool:
    """True when the setting selects the execute-api path; ValueError for an unknown value (never at import)."""
    if env is os.environ and root is None:
        key = os.environ.get(TRANSPORT_ENV)
        if key not in _CACHE:
            _CACHE[key] = _resolve(env, None)
        return _CACHE[key]
    return _resolve(env, root)
