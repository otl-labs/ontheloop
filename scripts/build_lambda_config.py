#!/usr/bin/env python3
"""Build configuration data + resolution for the Lambda build/deploy tool (Decision 104 pattern).

Holds constants (DuckLake dependency/extension/layer metadata, the DuckDB version
pin via the SSOT loader per Decision 99), the lazy build-contract loader + its four accessors,
Lambda file-pattern derivation, and the shared `_aws_profile_args` argv helper. Bottom of the
build_lambda_* import DAG -- imports nothing from build_lambda_packaging or build_lambda_deploy,
so those two may import from here with no cycle. See scripts/build_lambda.py for the CLI facade
that re-exports this module's public and test-patched symbols.
"""

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent

# DuckLake lockstep pin (OQ.12): derived from the SSOT (config/lambda/ducklake/version.yaml).
from scripts.aws_profile import resolve_aws_profile  # noqa: E402, I001
from src.common.ducklake_version import (  # noqa: E402, I001
    extension_platform as _extension_platform,
    pinned_duckdb_version as _pinned_duckdb_version,
)

PINNED_DUCKDB_VERSION = _pinned_duckdb_version()

# DuckLake deps layer (ducklake-deps): duckdb pinned exactly, plus the runtime's import-time deps.
# pyyaml is required by ducklake_runtime.load_field_semantics; boto3 is provided by the Lambda base.
#
# Decision 154 / rec-2862: every entry below is EXACT-pinned (never a floor pin, `>=`/`~=`). A
# floor pin left this build time-variant -- a PyPI release published inside a human-approval
# window (pytz 2026.3.post1, observed between the PR's byte-identical assert and the reviewer's
# approval) resolved to different bytes on rebuild, which is precisely the rec-2862 TOCTOU. Exact
# pins make the resolved set a function of this file's content alone, not of wall-clock timing.
# Versions below equal those already baked into the reviewed deps layer (VP5) -- this pin
# introduces zero artifact-byte change. Bumping any of these pins is a deliberate, reviewed
# version-bump PR, not a background drift.
DUCKLAKE_DEPS = [
    f"duckdb=={PINNED_DUCKDB_VERSION}",
    "psycopg2-binary==2.9.12",
    "python-ulid==4.0.1",
    # python-ulid imports `from typing_extensions import Self` unconditionally, but its dependency
    # marker only requires typing_extensions on python<3.11. Building for 3.12 therefore skips it,
    # so the write path ImportErrors at runtime (ModuleNotFoundError: typing_extensions). Pin it.
    "typing_extensions==4.16.0",
    # duckdb lazily imports pytz when it converts tz-aware Python datetimes to/from its TIMESTAMP
    # types (the SCD2 path binds UTC-aware ULID timestamps). duckdb declares no hard pytz dep, so it
    # must be bundled explicitly or the write/read paths raise InvalidInputException at runtime.
    "pytz==2026.3",
    "pyyaml==6.0.3",
]

# DuckLake extensions baked into the ducklake-extensions layer: (LOAD name, published file stem).
# DuckDB publishes the Postgres extension binary as postgres_scanner.duckdb_extension even though it
# LOADs as `postgres` (verified against the pinned duckdb / config/lambda/ducklake/version.yaml).
DUCKLAKE_EXTENSIONS = (("ducklake", "ducklake"), ("httpfs", "httpfs"), ("postgres", "postgres_scanner"))
DUCKLAKE_EXT_PLATFORM = _extension_platform()  # derived from config/lambda/ducklake/version.yaml
DUCKLAKE_EXT_URL_BASE = f"https://extensions.duckdb.org/v{PINNED_DUCKDB_VERSION}/{DUCKLAKE_EXT_PLATFORM}"
# Vendored fallback prefix (raw .duckdb_extension files), seeded when egress to the CDN is blocked.
DUCKLAKE_EXT_S3_PREFIX = f"ducklake-extensions/v{PINNED_DUCKDB_VERSION}"
# The DuckDB CDN 403s the default urllib User-Agent; a browser UA returns 200.
_EXT_FETCH_HEADERS = {"User-Agent": "Mozilla/5.0"}

# S3 key prefix for vendored AL2023/x86_64 pg_dump 16 binary + libpq.so.
# The binary is fetched at layer-build time from this S3 prefix (no pip wheel for pg_dump).
# Seeded by the operator via: aws s3 cp pg_dump s3://<bucket>/ducklake-pgclient/pg_dump16 --profile agent_platform
DUCKLAKE_PGCLIENT_S3_PREFIX = "ducklake-pgclient"
PINNED_PG_MAJOR = "16"

# The three DuckLake Lambda layers (deps + extensions + pgclient). Used by publish_canary_layers.
DUCKLAKE_LAYER_NAMES = (
    "ducklake-deps-layer",
    "ducklake-extensions-layer",
    "ducklake-pgclient-layer",
)


def ducklake_layer_key(zip_name: str) -> str:
    """The S3 key Terraform publishes *zip_name* from.

    An engine layer's key names its engine and a digest of its pins, so a build with other pins never
    overwrites it and a changed pin needs a new Terraform row (validate_ducklake_layer_rows).
    """
    pins = {
        "ducklake-deps-layer.zip": [_build_lambda_runtime(), *DUCKLAKE_DEPS],
        "ducklake-extensions-layer.zip": [DUCKLAKE_EXT_PLATFORM, *(stem for _name, stem in DUCKLAKE_EXTENSIONS)],
    }.get(zip_name)
    if pins is None:
        return f"lambda-packages/{zip_name}"
    digest = hashlib.sha256("\n".join([PINNED_DUCKDB_VERSION, *pins]).encode()).hexdigest()[:8]
    engine = PINNED_DUCKDB_VERSION.replace(".", "-")
    return f"lambda-packages/{zip_name.removesuffix('-layer.zip')}-{engine}-{digest}-layer.zip"


# Retained for backward compatibility with external callers and tests.
_LAMBDA_SCRIPTS = [
    "__init__.py",
    "aws_profile.py",
    "llm/client.py",
    "llm/utils.py",
    "s3_log_store.py",
    "tool_runtime.py",
]

# ---------------------------------------------------------------------------
# Build contract loader (T-1.16): lazy, cached, import-safe.
# A read or parse failure raises BuildContractError at the first accessor call, never at import.
# ---------------------------------------------------------------------------

_BUILD_CONTRACT_PATH = ROOT / "docs" / "contracts" / "build-lambda.yaml"
_BUILD_CONTRACT_REGISTRY: dict | None = None  # None until first accessor call


class BuildContractError(ValueError):
    """The build contract is missing, unparseable, or lacks a value the build reads."""


def _load_build_contract() -> dict:
    global _BUILD_CONTRACT_REGISTRY
    if _BUILD_CONTRACT_REGISTRY is not None:
        return _BUILD_CONTRACT_REGISTRY
    try:
        import yaml  # noqa: PLC0415

        raw = yaml.safe_load(_BUILD_CONTRACT_PATH.read_text(encoding="utf-8"))
        size, targets = raw["size_limit_bytes"], raw["deploy_targets"]
        prod, zips, layers = (targets[k] for k in ("prod_functions", "ducklake_function_zip_keys", "ducklake_layer_names"))
    except Exception as exc:
        raise BuildContractError(f"cannot read the build contract {_BUILD_CONTRACT_PATH}: {exc!r}") from exc
    if type(size) is not int or size <= 0:
        raise BuildContractError(f"size_limit_bytes in {_BUILD_CONTRACT_PATH} must be a positive integer, got {size!r}")
    if not isinstance(zips, dict):
        raise BuildContractError(f"ducklake_function_zip_keys in {_BUILD_CONTRACT_PATH} must be a mapping, got {zips!r}")
    for key, names in (
        ("prod_functions", prod),
        ("ducklake_layer_names", layers),
        ("ducklake_function_zip_keys", [*zips, *zips.values()]),
    ):
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
            raise BuildContractError(f"{key} in {_BUILD_CONTRACT_PATH} must hold non-empty strings, got {names!r}")
    _BUILD_CONTRACT_REGISTRY = {
        "size_limit_bytes": size,
        "deploy_targets": {
            "prod_functions": prod,
            "ducklake_function_zip_keys": zips,
            "ducklake_layer_names": layers,
        },
    }
    return _BUILD_CONTRACT_REGISTRY


def _build_size_limit_bytes() -> int:
    return _load_build_contract()["size_limit_bytes"]


def _build_lambda_runtime() -> str:
    """Lambda runtime identifier from the build contract; no fallback copy (rec-6156)."""
    import re  # noqa: PLC0415

    import yaml  # noqa: PLC0415

    try:
        value = yaml.safe_load(_BUILD_CONTRACT_PATH.read_text(encoding="utf-8"))["lambda_runtime"]
    except Exception as exc:
        raise ValueError(f"lambda_runtime unreadable in {_BUILD_CONTRACT_PATH}: {exc!r}") from exc
    if not isinstance(value, str) or not re.fullmatch(r"python3\.[0-9]+", value):
        raise ValueError(f"lambda_runtime in {_BUILD_CONTRACT_PATH} must match python3.N, got {value!r}")
    return value


def _build_lambda_python_version() -> str:
    return _build_lambda_runtime().removeprefix("python")


def _build_prod_function_names() -> list[str]:
    return list(_load_build_contract()["deploy_targets"]["prod_functions"])


def _build_ducklake_function_zip_keys() -> dict[str, str]:
    return dict(_load_build_contract()["deploy_targets"]["ducklake_function_zip_keys"])


def _build_ducklake_layer_names() -> list[str]:
    return list(_load_build_contract()["deploy_targets"]["ducklake_layer_names"])


def _get_lambda_file_patterns() -> list[str]:
    """Derive LAMBDA_FILE_PATTERNS from the union of all active manifests (CD.24)."""
    root_str = str(ROOT)
    injected = root_str not in sys.path
    if injected:
        sys.path.insert(0, root_str)
    try:
        from scripts.lambda_manifest import derive_lambda_file_patterns  # noqa: PLC0415

        return derive_lambda_file_patterns()
    except Exception:
        return []
    finally:
        if injected and root_str in sys.path:
            sys.path.remove(root_str)


# Derived at import time from the union of active manifests.
LAMBDA_FILE_PATTERNS: list[str] = _get_lambda_file_patterns()


def _resolve_profile(profile: str | None) -> str:
    """A given name as is; None becomes the resolved name, or "" (no --profile) when none resolves."""
    if profile is not None:
        return profile
    return resolve_aws_profile() or ""


def _aws_profile_args(profile: str) -> list[str]:
    """Return the `--profile <name>` argv tokens, or [] when profile is empty.

    GitHub-hosted OIDC runners resolve AWS credentials from the environment (no named profile);
    passing `--profile ""` to the aws CLI is an error, so an empty profile must omit the flag
    entirely rather than pass it empty.
    """
    return ["--profile", profile] if profile else []
