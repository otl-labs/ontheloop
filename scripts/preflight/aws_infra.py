"""The store's credentials and reader address in session preflight, for the ops_verbs adapter that runs on AWS."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, cast

from scripts import paths
from scripts.preflight import _common
from src.common.ducklake_reader_client import DuckLakeReader


def check_credentials() -> str:
    """Non-blocking credential check for the static-key assume-role chain.

    Runs `aws sts get-caller-identity` with the resolved profile (or the boto3
    default chain on Lambda/CI when resolve_aws_profile returns None). Returns
    "ok" on a clean exit, else "unavailable". There is no "expired" state: the
    static-key chain has no interactive login token -- the STS session auto-refreshes
    from the long-lived key. Exit-code only,
    so it stays correct under the agent proxy (which re-signs the identity it reports).
    """
    profile = _common.resolve_aws_profile()
    cmd = ["aws", "sts", "get-caller-identity"]
    if profile:
        cmd += ["--profile", profile]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            cwd=paths.current().project_root,
        )
        return "ok" if result.returncode == 0 else "unavailable"
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return "unavailable"


def s3_client() -> Any:
    """An S3 client on the profile that the credentials check uses, for a section that reads a record there."""
    import boto3  # noqa: PLC0415

    return boto3.Session(profile_name=_common.resolve_aws_profile()).client("s3")


def _handle_credentials_startup(creds_status: str) -> str:
    """Report credential health at preflight startup -- non-fatal (Decision 60).

    The static-key model has no interactive login step: the IAM key is a long-lived
    secret and the STS sessions auto-refresh from it. When credentials are unavailable we cannot "log in" to recover, so we
    emit loud, actionable guidance and CONTINUE in degraded mode rather than exiting
    (Decision 60: skip with actionable guidance, never silently weaken a gate).
    Returns *creds_status* unchanged.
    """
    if creds_status != "ok":
        profile = _common.resolve_aws_profile() or "<default-chain>"
        print(
            "[WARN] AWS credentials unavailable (static-key assume-role chain did not resolve).\n"
            f"       Verify the chain: bin/venv-python -m scripts.aws_identity caller-arn --profile {profile}\n"
            "       There is no interactive login to recover; if the long-lived\n"
            "       key was rotated, update the environment's AWS network secret. Continuing in DEGRADED mode:\n"
            "       warehouse reads via the DuckLake reader\n"
            "       fall back to the local cache or empty results.",
            file=sys.stderr,
        )
    return creds_status


def _prime_reader_url(creds_status: str) -> None:
    """Resolve the DuckLake reader URL once and cache it in DUCKLAKE_READER_URL.

    Subsequent _make_reader() calls find the env override and skip SSM
    (Decision 79 first-priority resolution). Non-fatal on failure: if URL
    resolution raises, the env var stays unset and each reader falls through
    to its own SSM resolution as before.
    """
    if creds_status != "ok":
        return
    if os.environ.get("DUCKLAKE_READER_URL"):
        return  # already primed (CI override or earlier call)
    try:
        url = cast(DuckLakeReader, _common._make_reader())._reader_url()
        if isinstance(url, str) and url:
            os.environ["DUCKLAKE_READER_URL"] = url
    except Exception as exc:  # noqa: BLE001
        import logging as _log  # noqa: PLC0415

        _log.getLogger(__name__).warning("session_preflight._prime_reader_url: URL resolution failed: %s", exc)
