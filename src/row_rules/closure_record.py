"""The rule for moving a work item into a resolved status: which closing record holds against the stored row.

Stdlib only and I/O-free, so the ops client's pre-check and the writer's own transaction evaluate one copy (Decision 210
cl.3 and cl.5). Every fact the module cannot decide from its arguments is the caller's to pass: the resolved statuses and
the argv prefixes a monitor closes. closure_refusal returns why a write is refused, or None; it never raises.

What a caller supplies and nothing here proves: that a verdict was measured, the closing sha (the record and the sha beside
it both come from the caller), and that an operator gave the approval an attested record cites. A basis is recomputed
from the stored row, so it holds only as far as the stored tags, source, acceptance, file and context do.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

CONTRACT_REF = "docs/contracts/git-ops.yaml::trailer_acceptance_gate"
HOLDS = "holds"
AWAITING_PROOF_TAG = "awaiting-proof"

STALE_NO_RECURRENCE = "stale_no_recurrence"
MONITOR_CLEARED = "monitor_cleared"
SYNTHETIC_PROBE = "synthetic_probe"
CLOSURE_BASES: frozenset[str] = frozenset({STALE_NO_RECURRENCE, MONITOR_CLEARED, SYNTHETIC_PROBE})

OPERATOR_APPROVAL = "operator_approval"
_ATTESTED_KEYS = frozenset({"rec_id", "attested", "approval_ref", "closure_verdict"})
MAX_REF = 200

# The one ci_rca monitor that files and closes its own rec shares its source with real CI failures, so its row is told
# apart by the file it stamps.
CI_RCA_MONITOR_FILE = "scripts/ci_rca/dedup.py"

SYNTHETIC_PROBE_FINGERPRINT = hashlib.sha256(b"dedup-probe-synthetic-marker").hexdigest()

# Timestamp-based inactivity-close bounds (purely deterministic; Decision 103 boundary).
INACTIVITY_WINDOW_DAYS = 30
INACTIVITY_MIN_AGE_DAYS = 14

CONTROL_OPERATORS = frozenset({"&&", "||", "|", ";"})
ASSERT_FLAG_RE = re.compile(r"^--assert-[\w-]+$")

# The stored columns the rule reads. A caller that fetches the row fetches these.
STORED_COLUMNS: tuple[str, ...] = (
    "status",
    "created_timestamp",
    "acceptance",
    "source",
    "file",
    "tags",
    "context_v2_json",
)

PrefixesFor = Callable[[str], Iterable[list[str]]]


@dataclass(frozen=True)
class ClosureRefusal:
    """Why a write into a resolved status is refused. awaiting_proof marks the one refusal no record can lift."""

    reason: str
    awaiting_proof: bool = False


def control_segments(cmd: str) -> list[list[str]]:
    """Quote-aware split of `cmd` into argv-token segments on shell control operators (&&, ||,
    |, ;), via shlex(posix=True, punctuation_chars=True) -- quoted content (a grep pattern
    containing a literal '|', for instance) is never mistaken for a control operator, unlike a
    naive str.split("|"). Returns [] on an unparseable (e.g. unbalanced-quote) command, never
    raises."""
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in CONTROL_OPERATORS:
            if current:
                segments.append(current)
            current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    return segments


def starts_with_prefix(cmd: str, prefixes: Iterable[list[str]]) -> bool:
    """True when `cmd` is one command segment whose argv starts with one of `prefixes`."""
    segments = control_segments(cmd)
    return len(segments) == 1 and any(segments[0][: len(prefix)] == prefix for prefix in prefixes)


def registered_probe_error(probe: object) -> Optional[str]:
    """None when `probe` is a registrable closable probe (a non-empty str that is exactly one control segment
    carrying an --assert-<name> token); else a one-line reason."""
    if not isinstance(probe, str):
        return f"probe is not a string ({type(probe).__name__})"
    if not probe.strip():
        return "probe is empty"
    segments = control_segments(probe)
    if len(segments) != 1:
        return "probe must be exactly one command segment"
    if not any(ASSERT_FLAG_RE.match(t) for t in segments[0]):
        return "probe carries no --assert-<name> token"
    return None


def closable_probes(entry: Mapping[str, Any]) -> tuple[str, ...]:
    """The registrable probes of one source registry entry."""
    probes = entry.get("acceptance_probes")
    return tuple(p for p in (probes if isinstance(probes, list) else []) if registered_probe_error(p) is None)


def probe_carrying(probes: Iterable[str], source: str, assert_token: str) -> str:
    """The one of `probes` whose control segment carries `assert_token` as a whole token; ValueError unless one does."""
    matches = [p for p in probes if assert_token in control_segments(p)[0]]
    if len(matches) != 1:
        raise ValueError(
            f"registered_probe: source {source!r} has {len(matches)} registered probe(s) carrying {assert_token!r}, expected 1"
        )
    return matches[0]


def monitor_closes_prefix(probes: Iterable[str], source: str, item: object) -> list[str]:
    """The argv tokens one monitor_closes item of `source` stands for: the one of `probes` that carries the item's first
    token, then the item's own arguments. Raises ValueError when the item is no string or names no single probe."""
    if not isinstance(item, str) or not item.split():
        raise ValueError(f"monitor_closes item {item!r} is not a non-empty string")
    token, *arguments = item.split()
    return control_segments(probe_carrying(probes, source, token))[0] + arguments


def monitor_closed_prefixes(entry: Mapping[str, Any]) -> list[list[str]]:
    """The argv prefixes one source registry entry says a monitor closes. An item that names no probe gives none; the
    registry's own check fails on it."""
    items, prefixes = entry.get("monitor_closes"), []
    for item in items if isinstance(items, list) else []:
        with suppress(ValueError):
            prefixes.append(monitor_closes_prefix(closable_probes(entry), str(entry.get("canonical_id")), item))
    return prefixes


def parse_context_json(raw: object) -> dict:
    """Best-effort parse of a context_v2_json cell (JSON string, dict, or None/malformed) into a
    plain dict. Never raises -- an absent or malformed blob parses to {}."""
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        loaded = json.loads(raw) if isinstance(raw, str) else {}
    except (json.JSONDecodeError, TypeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _parse_ts(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def is_inactive(
    context_v2_json: dict,
    created_timestamp: str,
    *,
    inactivity_window_days: int = INACTIVITY_WINDOW_DAYS,
    min_age_days: int = INACTIVITY_MIN_AGE_DAYS,
    now: Optional[datetime] = None,
) -> bool:
    """Purely TIMESTAMP-based deterministic inactivity predicate (Decision 103 boundary: a
    recorded proof licenses a direct close, no run-history data source needed).

    True iff BOTH: (a) last_seen (falling back to created_timestamp) is older than
    `inactivity_window_days`, AND (b) the rec's created-age is >= `min_age_days`. Both bounds
    must hold -- a rec that is merely old-since-last-seen but was only just created stays open
    (the age floor guards against closing something that never had a chance to recur yet).
    """
    reference = now if now is not None else datetime.now(timezone.utc)
    last_seen_raw = context_v2_json.get("last_seen") or created_timestamp
    last_seen = _parse_ts(last_seen_raw)
    created = _parse_ts(created_timestamp)
    if last_seen is None or created is None:
        return False
    inactive_enough = (reference - last_seen) > timedelta(days=inactivity_window_days)
    old_enough = (reference - created) >= timedelta(days=min_age_days)
    return inactive_enough and old_enough


def awaits_proof(row: Mapping[str, Any]) -> bool:
    """True when the row's tags hold AWAITING_PROOF_TAG."""
    return AWAITING_PROOF_TAG in (row.get("tags") or [])


def valid_approval_ref(ref: object) -> bool:
    return isinstance(ref, str) and 0 < len(ref) <= MAX_REF and not any(c.isspace() for c in ref)


def attested_refusal(record: dict) -> Optional[str]:
    if set(record) != _ATTESTED_KEYS:
        return f"an attested record carries exactly {sorted(_ATTESTED_KEYS)}"
    if record["attested"] != OPERATOR_APPROVAL:
        return f"unknown attestation {record['attested']!r}"
    if not valid_approval_ref(record["approval_ref"]):
        return f"the approval reference must be a token with no whitespace, at most {MAX_REF} characters"
    if not isinstance(record["closure_verdict"], str) or not record["closure_verdict"]:
        return "an attested record names its closure verdict"
    return None


def basis_refusal(
    basis: object, stored: Mapping[str, Any], stored_ctx: dict, *, prefixes_for: PrefixesFor, now: Optional[datetime] = None
) -> Optional[str]:
    """Why the stored row does not support `basis`, or None when it does.

    monitor_cleared needs a stored acceptance that starts with an argv prefix a monitor closes for the stored source (and
    the monitor's own file for ci_rca). synthetic_probe asks only that the row has the dedup probe's recorded shape
    (source ci_rca and its fixed fingerprint)."""
    source = stored.get("source")
    if not isinstance(basis, str) or basis not in CLOSURE_BASES:
        return f"unknown basis {basis!r}"
    if basis == MONITOR_CLEARED:
        acceptance = stored.get("acceptance")
        if not (
            isinstance(source, str) and isinstance(acceptance, str) and starts_with_prefix(acceptance, prefixes_for(source))
        ):
            return f"the stored acceptance does not start with a registered probe that a monitor closes for source {source!r}"
        if source == "ci_rca" and stored.get("file") != CI_RCA_MONITOR_FILE:
            return f"the stored ci_rca row names {stored.get('file')!r}, not {CI_RCA_MONITOR_FILE}"
        return None
    if source != "ci_rca":
        return f"the stored source is {source!r}, not ci_rca"
    if basis == SYNTHETIC_PROBE:
        if stored_ctx.get("fingerprint") != SYNTHETIC_PROBE_FINGERPRINT:
            return "the stored fingerprint is not the synthetic probe's"
        return None
    created = str(stored.get("created_timestamp") or "")
    if not is_inactive(stored_ctx, created, now=now):
        return (
            f"the stored row is not inactive (last_seen={stored_ctx.get('last_seen')!r}, created_timestamp={created!r}; "
            f"needs last_seen older than {INACTIVITY_WINDOW_DAYS} days and age >= {INACTIVITY_MIN_AGE_DAYS} days)"
        )
    return None


def holds_record_for(record: Optional[dict], rec_id: str, acceptance: Optional[str]) -> bool:
    """True iff record is a holds verdict keyed to rec_id and the sha256 of the CURRENT acceptance text."""
    if not isinstance(record, dict):
        return False
    acceptance_sha256 = hashlib.sha256((acceptance or "").encode("utf-8")).hexdigest()
    return (
        record.get("verdict") == HOLDS
        and record.get("rec_id") == rec_id
        and record.get("acceptance_sha256") == acceptance_sha256
    )


def verdict_refusal(
    existing_status: Optional[str],
    new_status: Optional[str],
    rec_id: str,
    acceptance: Optional[str],
    closing_sha: Optional[str],
    record: Optional[dict],
    *,
    resolved: Collection[str],
) -> Optional[str]:
    """Why a verdict record, or no record, does not license a write whose resulting status is resolved; None when it does,
    or when the write ends in no resolved status. A write that leaves the status as it was needs no record.

    `closing_sha` is compared against `record["sha"]` as an INDEPENDENT input, never read back out of `record`: doing the
    latter would make the sha arm a self-comparison."""
    if new_status not in resolved or (record is None and existing_status == new_status):
        return None
    if record is None:
        return (
            f"a move into {new_status!r} carries no record: pass a holds verdict, a closure basis or an "
            f"attested operator approval as acceptance_verdict. See {CONTRACT_REF}."
        )
    if not holds_record_for(record, rec_id, acceptance) or record.get("sha") != closing_sha:
        return (
            "acceptance_verdict record does not resolve to a holds verdict keyed to this "
            f"rec, its current acceptance text and closing sha {closing_sha!r} -- record={record!r}. "
            f"See {CONTRACT_REF} (Decision 201)."
        )
    return None


def closure_refusal(
    stored: Mapping[str, Any],
    resulting: Mapping[str, Any],
    rec_id: str,
    closing_sha: Optional[str],
    record: Optional[dict],
    *,
    resolved: Collection[str],
    prefixes_for: PrefixesFor,
    now: Optional[datetime] = None,
) -> Optional[ClosureRefusal]:
    """Why this write may not end in a resolved status, or None.

    A stored row that awaits proof is refused any move into a resolved status first, whatever the record. A verdict
    record or no record takes verdict_refusal, and a verdict must also be keyed to the STORED acceptance, so a write
    cannot bring the text its own verdict was measured on. A basis or attested record licenses only a close and is
    checked on every write into a resolved status; a basis is recomputed from the stored row, never from the write."""
    status = resulting.get("status")
    if awaits_proof(stored) and status in resolved and status != stored.get("status"):
        return ClosureRefusal(
            f"PROOF-GATED: a move into {status!r} is refused while the rec awaits a post-merge proof "
            "(docs/contracts/post-merge-proof.yaml closer). `bin/venv-python -m scripts.ops_portal.awaiting_proof_tag list` "
            "names the plan. It closes on that plan's all-PASS proof merge, or a plan amendment unbundles it.",
            awaiting_proof=True,
        )
    if not isinstance(record, dict) or not {"basis", "attested"} & set(record):
        for acceptance in dict.fromkeys((resulting.get("acceptance"), stored.get("acceptance"))):
            reason = verdict_refusal(stored.get("status"), status, rec_id, acceptance, closing_sha, record, resolved=resolved)
            if reason is not None:
                return ClosureRefusal(reason)
        return None
    if status not in resolved:
        refusal: Optional[str] = "a closure basis or attested record licenses only a close"
    elif record.get("rec_id") != rec_id:
        refusal = f"the record names {record.get('rec_id')!r}"
    elif closing_sha is not None:
        refusal = "a basis or attested record is not commit-bound (no closing sha)"
    elif "attested" in record:
        refusal = attested_refusal(record)
    elif set(record) != {"rec_id", "basis"}:
        refusal = "a basis record carries exactly rec_id and basis"
    else:
        ctx = parse_context_json(stored.get("context_v2_json"))
        refusal = basis_refusal(record["basis"], stored, ctx, prefixes_for=prefixes_for, now=now)
    if refusal is None:
        return None
    return ClosureRefusal(f"closure record refused: {refusal} -- record={record!r}. See {CONTRACT_REF}.")
# timing trial, never merged
