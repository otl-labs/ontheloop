"""DuckLake/DuckDB version SSOT loader (OQ.12 / PLAN-duckdb-pin-bump-1-5-4).

Single source of truth: config/lambda/ducklake/version.yaml.
Imports stdlib + pyyaml ONLY (no duckdb/ulid) so build_lambda can import this
without the heavy Lambda deps. Never raises at import; fails loudly on explicit
call if the config is missing or malformed (Decision 55 / AGENTS.md no-import-raise).

Env override: DUCKLAKE_VERSION_CONFIG -- set to a custom version.yaml path to
override the default (mirrors the DUCKLAKE_FIELD_SEMANTICS_PATH pattern).

DUCKLAKE_ENGINE_VERSION names the engine a deployed function's layers carry. Layers and environment change in one
AWS call and code in another, so a function that states its engine never sees a pin that disagrees with its layer.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

_VERSION_CONFIG_ENV = "DUCKLAKE_VERSION_CONFIG"
_ENGINE_VERSION_ENV = "DUCKLAKE_ENGINE_VERSION"
_DEFAULT_VERSION_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "lambda" / "ducklake" / "version.yaml"


def _version_config_path() -> Path:
    """Resolve the version config YAML path (env override for tests / Lambda-bundle relocation)."""
    override = os.environ.get(_VERSION_CONFIG_ENV)
    return Path(override) if override else _DEFAULT_VERSION_CONFIG_PATH


@lru_cache(maxsize=4)
def _load_version_config_cached(path_str: str) -> dict:
    import yaml  # noqa: PLC0415 -- deferred to avoid import-time cost when unused

    raw = Path(path_str).read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError(f"ducklake version config at {path_str!r} must be a YAML mapping, got {type(data)}")
    if "duckdb_version" not in data:
        raise ValueError(f"ducklake version config at {path_str!r} is missing required key 'duckdb_version'")
    return data


def _load_version_config(path: str | Path | None = None) -> dict:
    """Load + cache the version config. Pass `path` to override (tests)."""
    resolved = Path(path) if path is not None else _version_config_path()
    return _load_version_config_cached(str(resolved))


def pinned_duckdb_version(path: str | Path | None = None) -> str:
    """Return the pinned DuckDB version string from the SSOT (e.g. '1.5.4')."""
    return _load_version_config(path)["duckdb_version"]


def expected_engine_version(path: str | Path | None = None) -> str:
    """Return the engine this process must run: the function's own setting when present, else the pin.

    A setting that is empty or names an engine outside verified_engine_versions raises ValueError.
    """
    stated = os.environ.get(_ENGINE_VERSION_ENV)
    if stated is None:
        return pinned_duckdb_version(path)
    verified = _load_version_config(path).get("verified_engine_versions") or []
    if not isinstance(verified, list) or stated not in verified:
        raise ValueError(f"{_ENGINE_VERSION_ENV}={stated!r} is not in verified_engine_versions {verified}")
    return stated


def ducklake_format(path: str | Path | None = None) -> str:
    """Return the DuckLake catalog format version from the SSOT (e.g. 'v1.0')."""
    return _load_version_config(path).get("ducklake_format", "v1.0")


def extension_platform(path: str | Path | None = None) -> str:
    """Return the extension platform string from the SSOT (e.g. 'linux_amd64')."""
    return _load_version_config(path).get("extension_platform", "linux_amd64")


def attach_format_option(engine_version: str, path: str | Path | None = None) -> str:
    """ATTACH option holding a catalog at the declared format, or '' on a 1.x engine.

    A 2.x engine creates format 1.1 catalogs unless told otherwise; 1.5.4 cannot open those, and rejects the option.
    """
    if int(engine_version.split(".", 1)[0]) < 2:
        return ""
    return f", DUCKLAKE_VERSION '{ducklake_format(path).removeprefix('v')}'"
