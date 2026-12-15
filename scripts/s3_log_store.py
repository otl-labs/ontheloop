"""Unified S3 log read/write module with local fallback.

When S3_LOG_BUCKET is set, reads and writes go to S3.
When unset (local development), falls back to logs/{key} relative to repo root.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Literal

try:
    import boto3

    _BOTO3_AVAILABLE = True
except ImportError:
    _BOTO3_AVAILABLE = False

logger = logging.getLogger(__name__)

# Repo root: two levels up from this file (scripts/ -> repo root)
_REPO_ROOT = Path(__file__).parent.parent
_LOGS_DIR = _REPO_ROOT / "logs"

# ---------------------------------------------------------------------------
# Declarative priority-queue key registry, mirrored from docs/contracts/log-storage.yaml.
# Ops writes themselves transit the portal on the DuckLake boundary (Decision 84); this
# module only reads/writes JSONL.
# ---------------------------------------------------------------------------

_OPS_PRIORITY_QUEUE_KEY = "priority-queue/.priority-queue.jsonl"

# Fallback constant -- identical to the routing value above and equal to the
# docs/contracts/log-storage.yaml routing block (anti-drift, T-1.15).
FALLBACK_PRIORITY_QUEUE_KEY: str = _OPS_PRIORITY_QUEUE_KEY

# Lazy YAML registry (T-1.15): loaded on first accessor call, never at import.
_LOG_STORAGE_CONTRACT_PATH = _REPO_ROOT / "docs/contracts/log-storage.yaml"
_LOG_STORAGE_REGISTRY: dict | None = None


def _load_log_storage_registry() -> dict:
    """Load and cache the routing block from log-storage.yaml; fall back to constants on any error."""
    global _LOG_STORAGE_REGISTRY  # noqa: PLW0603
    if _LOG_STORAGE_REGISTRY is not None:
        return _LOG_STORAGE_REGISTRY
    try:
        import yaml  # noqa: PLC0415

        with open(_LOG_STORAGE_CONTRACT_PATH, encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        routing = doc["routing"]
        result: dict = {
            "priority_queue_key": routing["priority_queue_key"],
        }
    except Exception:  # noqa: BLE001
        result = {
            "priority_queue_key": FALLBACK_PRIORITY_QUEUE_KEY,
        }
    _LOG_STORAGE_REGISTRY = result
    return _LOG_STORAGE_REGISTRY


def get_priority_queue_key() -> str:
    """Return the canonical priority-queue S3 key, sourced from log-storage.yaml or in-code fallback."""
    return _load_log_storage_registry()["priority_queue_key"]


def get_backend() -> Literal["s3", "local"]:
    """Return 's3' if S3_LOG_BUCKET is set and boto3 is available, else 'local'."""
    bucket = os.environ.get("S3_LOG_BUCKET", "").strip()
    if bucket and _BOTO3_AVAILABLE:
        return "s3"
    return "local"


def _get_bucket() -> str:
    """Return the S3 bucket name from environment."""
    return os.environ.get("S3_LOG_BUCKET", "").strip()


def _get_s3_client():  # type: ignore[return]
    """Return a boto3 S3 client using AWS_PROFILE if set."""
    if not _BOTO3_AVAILABLE:
        raise RuntimeError("boto3 is not available; cannot use S3 backend")
    profile = os.environ.get("AWS_PROFILE")
    if profile:
        session = boto3.Session(profile_name=profile)
        return session.client("s3", region_name="eu-west-2")
    return boto3.client("s3", region_name="eu-west-2")


def _local_path(key: str) -> Path:
    """Map a log key to a local file path under logs/."""
    return _LOGS_DIR / key


def read_jsonl(key: str) -> list[dict]:
    """Read all lines from S3 or local file.

    Args:
        key: Log key, e.g. '.recommendations-log.jsonl' or 'recommendations/recs.jsonl'

    Returns:
        List of parsed JSON objects. Empty list if file does not exist or is empty.
    """
    if get_backend() == "s3":
        return _read_jsonl_s3(key)
    return _read_jsonl_local(key)


def _read_jsonl_local(key: str) -> list[dict]:
    path = _local_path(key)
    if not path.exists():
        return []
    results: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                results.append(json.loads(stripped))
            except json.JSONDecodeError as exc:
                logger.warning("Skipping malformed JSON on line %d of %s: %s", lineno, path, exc)
    return results


def _read_jsonl_s3(key: str) -> list[dict]:
    bucket = _get_bucket()
    try:
        client = _get_s3_client()
        response = client.get_object(Bucket=bucket, Key=key)
        body = response["Body"].read().decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        if hasattr(exc, "response") and exc.response.get("Error", {}).get("Code") == "NoSuchKey":  # type: ignore[union-attr]
            return []
        logger.warning("S3 read failed for %s/%s, falling back to local: %s", bucket, key, exc)
        return _read_jsonl_local(key)

    results: list[dict] = []
    for lineno, line in enumerate(body.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            results.append(json.loads(stripped))
        except json.JSONDecodeError as exc:
            logger.warning("Skipping malformed JSON on line %d of s3://%s/%s: %s", lineno, bucket, key, exc)
    return results


def append_jsonl(key: str, entry: dict) -> bool:
    """Append a single JSON line to S3 or local file.

    Args:
        key: Log key, e.g. '.retro-lite-log.jsonl'
        entry: Dictionary to serialise as a single JSON line.

    Returns:
        True on success, False on failure.
    """
    backend = get_backend()
    if backend == "local" and os.environ.get("PYTEST_CURRENT_TEST"):
        logger.warning(
            "Skipping local append for %s (PYTEST_CURRENT_TEST set)",
            key,
        )
        return True
    if backend == "s3":
        return _append_jsonl_s3(key, entry)
    return _append_jsonl_local(key, entry)


def _append_jsonl_local(key: str, entry: dict) -> bool:
    path = _local_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError as exc:
        logger.error("Failed to append to %s: %s", path, exc)
        return False


def _append_jsonl_s3(key: str, entry: dict) -> bool:
    bucket = _get_bucket()
    new_line = json.dumps(entry, ensure_ascii=False) + "\n"
    try:
        client = _get_s3_client()
        # Read existing content
        try:
            response = client.get_object(Bucket=bucket, Key=key)
            existing = response["Body"].read().decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            if hasattr(exc, "response") and exc.response.get("Error", {}).get("Code") == "NoSuchKey":  # type: ignore[union-attr]
                existing = ""
            else:
                logger.warning("S3 read failed for append %s/%s, falling back to local: %s", bucket, key, exc)
                return _append_jsonl_local(key, entry)
        # Write updated content
        updated = existing + new_line
        client.put_object(Bucket=bucket, Key=key, Body=updated.encode("utf-8"))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("S3 append failed for %s/%s, falling back to local: %s", bucket, key, exc)
        return _append_jsonl_local(key, entry)


def overwrite_jsonl(key: str, entries: list[dict]) -> bool:
    """Write *entries* as a newline-delimited JSON file, replacing any existing content.

    Unlike ``append_jsonl`` (which appends a single entry), this function
    replaces the entire file so downstream consumers always see a fresh snapshot.

    Args:
        key: Log key, e.g. ``'priority-queue/.priority-queue.jsonl'``
        entries: List of dicts to serialise.  An empty list writes an empty file.

    Returns:
        True on success, False on failure.
    """
    backend = get_backend()
    if backend == "local" and os.environ.get("PYTEST_CURRENT_TEST"):
        logger.warning(
            "Skipping local overwrite for %s (PYTEST_CURRENT_TEST set)",
            key,
        )
        return True
    if backend == "s3":
        return _overwrite_jsonl_s3(key, entries)
    return _overwrite_jsonl_local(key, entries)


def _overwrite_jsonl_local(key: str, entries: list[dict]) -> bool:
    path = _local_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError as exc:
        logger.error("Failed to overwrite %s: %s", path, exc)
        return False


def _overwrite_jsonl_s3(key: str, entries: list[dict]) -> bool:
    bucket = _get_bucket()
    body = "\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
    if entries:
        body += "\n"
    try:
        client = _get_s3_client()
        client.put_object(Bucket=bucket, Key=key, Body=body.encode("utf-8"))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to overwrite S3 %s/%s: %s", bucket, key, exc)
        return False


def list_keys(prefix: str) -> list[str]:
    """List keys under prefix (S3) or matching glob pattern (local).

    Args:
        prefix: Key prefix for S3, or glob pattern suffix for local (relative to logs/).

    Returns:
        List of key strings.
    """
    if get_backend() == "s3":
        return _list_keys_s3(prefix)
    return _list_keys_local(prefix)


def _list_keys_local(prefix: str) -> list[str]:
    base = _LOGS_DIR
    # Interpret prefix as a glob pattern relative to logs/
    return [str(p.relative_to(_LOGS_DIR)).replace("\\", "/") for p in base.glob(prefix)]


def _list_keys_s3(prefix: str) -> list[str]:
    bucket = _get_bucket()
    try:
        client = _get_s3_client()
        paginator = client.get_paginator("list_objects_v2")
        keys: list[str] = []
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                keys.append(obj["Key"])
        return keys
    except Exception as exc:  # noqa: BLE001
        logger.warning("S3 list failed for %s/%s, returning empty: %s", bucket, prefix, exc)
        return []
