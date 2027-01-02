"""Read-only acceptance probes for the self-closing convergence sensors (`--assert-converged`, `--assert-no-drift`,
`--assert-columns-match`).

Exit 0 when the sensor's close leg would close, 1 while it would stay open, 2 when any read fails (UNMEASURABLE).
Never escalates, files or writes.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any, Callable, Optional

from scripts.convergence_health.approvals import (
    _make_github_caller,
    find_stuck_gated_approvals,
    find_unfinished_apply,
)
from scripts.convergence_health.assess import assess_health
from scripts.convergence_health.code_drift import ducklake_stale_functions, prod_stale_functions
from scripts.convergence_health.column_drift import measure
from scripts.convergence_health.escalate import over_threshold
from scripts.convergence_health.record import read_convergence_record

_UNMEASURABLE = "[convergence_health] UNMEASURABLE"


def _recording_git_runner(failures: list[str]) -> Callable[[list[str]], str]:
    """A git runner that records every non-zero exit, so a failed read is never mistaken for an empty result."""

    def _run(cmd: list[str]) -> str:
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)  # noqa: S603
        if done.returncode != 0:
            failures.append(f"{' '.join(cmd[:3])} exited {done.returncode}")
        return done.stdout.strip()

    return _run


def main_assert_converged(
    *,
    s3_client: Any,
    gh_caller: Optional[Callable[[str], Any]] = None,
    git_runner: Optional[Callable[[list[str]], str]] = None,
) -> int:
    """`--assert-converged` acceptance probe: 0 when escalate()'s own predicate holds no trigger (the close leg's
    condition), 1 while one holds, 2 when any read fails. Read-only: never escalates or files."""
    try:
        record = read_convergence_record(s3_client)
        if record is None:
            print(f"{_UNMEASURABLE}: no convergence record")
            return 2
        token = os.environ.get("GH_TOKEN", "") or os.environ.get("GITHUB_TOKEN", "")
        if not token:
            print(f"{_UNMEASURABLE}: neither GH_TOKEN nor GITHUB_TOKEN is set")
            return 2
        base_caller = gh_caller or _make_github_caller(token)
        api_errors: list[BaseException] = []

        def _caller(url: str) -> Any:
            try:
                return base_caller(url)
            except Exception as exc:
                api_errors.append(exc)
                raise

        stuck = find_stuck_gated_approvals(gh_caller=_caller)
        git_failures: list[str] = []
        verdict = assess_health(
            record,
            stuck_approvals=stuck,
            git_runner=git_runner or _recording_git_runner(git_failures),
            unfinished_apply=lambda: find_unfinished_apply(gh_caller=_caller),
        )
        if api_errors or git_failures:
            print(f"{_UNMEASURABLE}: {[str(e) for e in api_errors] + git_failures}")
            return 2
    except Exception as exc:  # noqa: BLE001
        print(f"{_UNMEASURABLE}: {type(exc).__name__}: {exc}")
        return 2
    if over_threshold(verdict):
        print(
            f"[convergence_health] assert_converged NOT CONVERGED: status={verdict.status} "
            f"red_age_hours={verdict.red_age_hours} unapplied_backlog={verdict.unapplied_backlog} "
            f"stuck_approvals={len(verdict.stuck_approvals)} pending_codification={bool(verdict.pending_codification)}"
        )
        return 1
    print("[convergence_health] assert_converged OK")
    return 0


_RECORD_STATES: dict[str, Optional[str]] = {
    "green": None,
    "no-pending-gated": "pending_gated",
    "no-pending-codification": "pending_codification",
}


def main_assert_record(state: Optional[str], *, s3_client: Any) -> int:
    """`--assert-record <green|no-pending-gated|no-pending-codification>` read-only probe: 0 when the stored convergence
    record is green and, for the no-pending states, carries no such marker; 1 when not; 2 for a missing or unknown state, no
    record or a failed read. A red record never holds: an escalation removes the marker as it turns the record red."""
    if state not in _RECORD_STATES:
        print(f"{_UNMEASURABLE}: state {state!r} is not one of {sorted(_RECORD_STATES)}")
        return 2
    try:
        record = read_convergence_record(s3_client)
        if not isinstance(record, dict) or "status" not in record:
            print(f"{_UNMEASURABLE}: no readable convergence record")
            return 2
    except Exception as exc:  # noqa: BLE001
        print(f"{_UNMEASURABLE}: {type(exc).__name__}: {exc}")
        return 2
    marker = _RECORD_STATES[state]
    held = record["status"] == "green" and not (marker and record.get(marker))
    print(f"[convergence_health] assert_record {state}: {'OK' if held else 'NOT HELD'} (status={record['status']})")
    return 0 if held else 1


def main_assert_no_drift(
    channel: Optional[str],
    profile: Optional[str] = None,
    *,
    s3_client: Any = None,
    git_runner: Optional[Callable[[list[str]], str]] = None,
    target_resolver: Optional[Callable[[], Optional[str]]] = None,
) -> int:
    """`--assert-no-drift <ducklake|prod>` acceptance probe: 0 when the channel's stale list is empty, 1 naming the
    stale functions, 2 for a missing or unknown channel or any failed read. Read-only."""
    derive = {"ducklake": ducklake_stale_functions, "prod": prod_stale_functions}.get(channel or "")
    if derive is None:
        print(f"{_UNMEASURABLE}: channel {channel!r} is not ducklake or prod")
        return 2
    git_failures: list[str] = []
    try:
        stale, _sha, _note = derive(git_runner or _recording_git_runner(git_failures), s3_client, profile, target_resolver)
    except Exception as exc:  # noqa: BLE001
        print(f"{_UNMEASURABLE}: {type(exc).__name__}: {exc}")
        return 2
    if git_failures:
        print(f"{_UNMEASURABLE}: {git_failures}")
        return 2
    if stale:
        print(f"[convergence_health] assert_no_drift STALE ({channel}): {sorted(stale)}")
        return 1
    print(f"[convergence_health] assert_no_drift OK ({channel})")
    return 0


def main_assert_columns_match(profile: Optional[str] = None) -> int:
    """`--assert-columns-match` acceptance probe: 0 when both catalogs were read and no finding is left, 1 naming the
    findings, 2 when any read fails or a reader does not serve the action yet. Read-only."""
    try:
        findings = measure(profile=profile).findings
    except Exception as exc:  # noqa: BLE001
        print(f"{_UNMEASURABLE}: {type(exc).__name__}: {exc}")
        return 2
    for line in findings:
        print(f"[convergence_health] assert_columns_match DRIFT {line}")
    if findings:
        return 1
    print("[convergence_health] assert_columns_match OK")
    return 0
