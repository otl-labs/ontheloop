"""The CLI close rule: an --update-rec into a bound status names its closure verdict and the basis (rec-3096).

Client-side only. update_rec stays the one enforcement site for Decision 201's acceptance gate (cl.2); the refusal of a
non-holds record here is a derived pre-check for a clearer message, never authoritative. Both CLI routes pass
update_rec a record: the run's verdict, or an attested record of the approval reference. update_rec itself refuses a
close with no record. The rule reads no rec row: it binds on the requested status. The approval reference is an
unverified claim (shape only): verifying it is rec-6402's, recording who wrote a close is rec-6347's.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import yaml

from scripts.ops_portal import closure_gate
from scripts.ops_portal.closure_basis import MAX_REF, attested_record_for, valid_approval_ref
from scripts.paths import contract_schema

_CONTRACT = "recommendation-relevance.yaml"
_DECLINED_ONLY = "operator_declined"


@dataclass(frozen=True)
class CloseBasis:
    resolution: Optional[str]
    update_kwargs: dict[str, Any] = field(default_factory=dict)


def close_verdicts() -> list[str]:
    """The allowed --closure-verdict values: the close_proposed verdicts by reference plus operator_declined."""
    try:
        doc = yaml.safe_load(contract_schema(_CONTRACT).read_text(encoding="utf-8"))
        verdicts = list(doc["closure_split"]["close_proposed"]["verdicts"])
        extra = list(doc["cli_close_basis"]["extra_verdicts"])
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise ValueError(f"{_CONTRACT} cli_close_basis is missing or malformed: {type(exc).__name__}: {exc}") from exc
    return verdicts + [v for v in extra if v not in verdicts]


def _suffix(resolution: Optional[str], inner: str) -> str:
    basis = f"[{inner}]"
    return f"{resolution} {basis}" if resolution else basis


def _read_run(rec_id: str, verdict_run: int, read_verdict: Optional[Callable[..., Any]]) -> Any:  # noqa: ANN401 -- a RunVerdict, late-bound
    if read_verdict is None:
        read_verdict = importlib.import_module("scripts.ops_portal.trailer_run_verdict").read_run_verdict
    rv = read_verdict(rec_id, verdict_run)
    if rv.refusal:
        raise ValueError(rv.refusal)
    record = rv.record or {}
    if record.get("rec_id") != rec_id:
        raise ValueError(f"the run's record is for {record.get('rec_id')}, not {rec_id}")
    if record.get("verdict") != "holds":
        raise ValueError(
            f"run {rv.run_url} acceptance verdict is {record.get('verdict') or 'absent'}: fails never closes; unmeasurable "
            "or out_of_grammar: strengthen the acceptance and re-run (ci-rca-lifecycle.yaml manual_route)"
        )
    return rv


def cli_close_basis(
    rec_id: str,
    status: Optional[str],
    resolution: Optional[str],
    closure_verdict: Optional[str],
    verdict_run: Optional[int],
    approval_ref: Optional[str],
    *,
    read_verdict: Optional[Callable[..., Any]] = None,
) -> CloseBasis:
    if status not in closure_gate.bound_statuses():
        if closure_verdict is not None or verdict_run is not None or approval_ref is not None:
            raise ValueError(
                "--closure-verdict, --verdict-run and --closure-approval-ref apply only to a close "
                f"(--status {' | '.join(sorted(closure_gate.bound_statuses()))})"
            )
        return CloseBasis(resolution)
    allowed = close_verdicts()
    if closure_verdict is None:
        raise ValueError(
            f"--closure-verdict is required for --status {status} (one of {', '.join(allowed)}; {_CONTRACT} cli_close_basis)"
        )
    if closure_verdict not in allowed:
        raise ValueError(f"--closure-verdict {closure_verdict!r} is not one of {', '.join(allowed)}")
    if closure_verdict == _DECLINED_ONLY and status != "declined":
        raise ValueError(f"--closure-verdict {_DECLINED_ONLY} is accepted only with --status declined")
    if verdict_run is not None and approval_ref is not None:
        raise ValueError("--verdict-run and --closure-approval-ref are one basis: give only one")
    if verdict_run is not None:
        if closure_verdict != "satisfied":
            raise ValueError("--verdict-run applies only to --closure-verdict satisfied")
        rv = _read_run(rec_id, verdict_run, read_verdict)
        inner = f"closure_verdict={closure_verdict}; verdict_run={rv.run_url}"
        return CloseBasis(_suffix(resolution, inner), {"acceptance_verdict": rv.record, "closing_sha": rv.closing_sha})
    if approval_ref is None:
        raise ValueError(
            f"--closure-verdict {closure_verdict} needs --closure-approval-ref <operator approval ref>"
            + (" or --verdict-run <main CI run id>" if closure_verdict == "satisfied" else "")
        )
    if not valid_approval_ref(approval_ref):
        raise ValueError(f"--closure-approval-ref must be a token with no whitespace, at most {MAX_REF} characters")
    return CloseBasis(
        _suffix(resolution, f"closure_verdict={closure_verdict}; approval_ref={approval_ref}"),
        {"acceptance_verdict": attested_record_for(rec_id, approval_ref, closure_verdict)},
    )
# timing trial, never merged
