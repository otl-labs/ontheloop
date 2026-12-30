"""The full tier's data-quality freshness step (`ensure_fresh_dq`), this repository's own (see _repository_steps.py)."""

from __future__ import annotations

import time
from pathlib import Path

from scripts import aws_identity
from scripts.checks import _common, registry, validation_result

_DQ_FRESHNESS_SECONDS = 3600  # 1 hour


def _ensure_fresh_dq_body(failed: list[str], dq_file: Path) -> None:
    if dq_file.exists():
        age_seconds = time.time() - dq_file.stat().st_mtime
        if age_seconds <= _DQ_FRESHNESS_SECONDS:
            print(f"DQ cache fresh ({age_seconds / 60:.1f}m old) -- skipping data_quality_runner.")
            registry.skipped("DQ cache fresh -- runner not needed")
            return
        print(f"DQ cache stale ({age_seconds / 3600:.1f}h old) -- re-running data_quality_runner.")
    else:
        print("DQ cache missing -- running data_quality_runner.")

    try:
        aws_identity.probe_credentials()
    except Exception as exc:  # noqa: BLE001 -- discrimination is the point; a bug must fail, not skip
        if aws_identity.is_credentials_unavailable(exc):
            print(
                "AWS credentials not available -- skipping data_quality_runner auto-invoke. "
                "Ensure AWS credentials are configured to enable DQ refresh (Decision 57)."
            )
            registry.skipped(f"AWS credentials unavailable: {type(exc).__name__}")
        else:
            print(f"FAIL: unexpected error checking AWS credentials: {type(exc).__name__}: {exc}")
            failed.append(f"Ensure fresh DQ results: unexpected credential-check error ({type(exc).__name__}: {exc})")
        return

    registry.examined(1, unit="dq_refresh_invocations")
    _common.invoke_step("Data quality runner", [_common.PYTHON, "-m", "scripts.data_quality_runner"], failed)


def ensure_fresh_dq_results(failed: list[str]) -> None:
    """Auto-invoke data_quality_runner if logs/debug/dq-latest.json is missing or stale.

    Called during the presubmit tier so the DQ verifier sees fresh data instead
    of SKIPPING on staleness or absence.

    Decision 57: when credentials are unavailable, prints an actionable message and skips rather
    than crashing. Decision 170: wrapped in registry.outcome_scope so this scaffold's declared
    outcome (skip / examined / undeclared-turned-failed) is harvested into the run's accounting
    evidence alongside every registered check's.
    """
    print("\n=== Ensure fresh DQ results ===")
    dq_file = _common.ROOT / "logs" / "debug" / "dq-latest.json"
    before = len(failed)
    with registry.outcome_scope("ensure_fresh_dq", kind="scaffold"):
        _ensure_fresh_dq_body(failed, dq_file)
    validation_result.record_scaffold_outcome("ensure_fresh_dq", before, failed)
