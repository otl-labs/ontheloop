"""Whether PROJECT_CONTEXT.md still describes this repository's roadmap (rec-8088). Loaded by _repository_sections.py."""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys

from scripts import paths

# The two fail-open reasons _check_endstate_drift returns when it could not compare
# the fingerprint at all. Both used to render as SILENCE, which a consumer reads as "clean".
_ENDSTATE_SKIPPED_REASONS = frozenset({"stamp_absent", "parse_error"})


def print_endstate_drift_advisory(endstate_drift: dict) -> None:
    """Print the Platform End-State fingerprint advisory (see _check_endstate_drift).

    Always names WHY. The stale line carries its reason and the ref it resolved, so the three
    previously byte-identical stale causes are three distinct lines; both fail-open branches print
    a SKIPPED line saying drift is UNKNOWN, not clean, instead of nothing; and a reason neither
    vocabulary names -- a legacy space-separated note from an older version, or a value that
    is not even a string -- also prints a SKIPPED line, because silence is what a consumer reads
    as clean. SILENCE means IN-SYNC ALONE.

    The reason is resolved through str() BEFORE the _ENDSTATE_SKIPPED_REASONS membership test:
    membership on an unhashable value (a list- or dict-valued reason) raises TypeError, and this
    renderer runs on main()'s thread. Reads every field with .get so a partial dict cannot raise.
    """
    reason = str(endstate_drift.get("reason") or endstate_drift.get("note") or "unspecified")
    if endstate_drift.get("stale"):
        new_ids = endstate_drift.get("new_ids") or []
        ids_note = f" (new ids: {new_ids})" if new_ids else ""
        print(
            "Advisory: Platform End-State fingerprint stale -- roadmap has new tier_item IDs since "
            f"the stamp.{ids_note} reason={reason} stamp_ref={endstate_drift.get('stamp_ref') or 'none'}",
            file=sys.stderr,
        )
        return
    if reason == "ok":
        return
    if reason in _ENDSTATE_SKIPPED_REASONS:
        print(
            f"Advisory: Platform End-State drift check SKIPPED -- reason={reason}; the fingerprint "
            "could not be compared, so drift is UNKNOWN, not clean.",
            file=sys.stderr,
        )
        return
    print(
        f"Advisory: Platform End-State drift check SKIPPED -- unrecognized reason={reason!r}; drift is UNKNOWN, not clean.",
        file=sys.stderr,
    )


def _check_endstate_drift() -> dict:
    """Advisory drift check: compare the sha256 fingerprint stamped in PROJECT_CONTEXT.md
    against the current sha256 of the sorted ROADMAP-PLATFORM.yaml tier_item ID set.

    Returns a dict {stale, synthesized_hash, current_hash, new_ids, stamp_ref, reason}. ``reason``
    is drawn from a CLOSED seven-value vocabulary -- ok, stamp_absent, parse_error,
    stamp_ref_not_a_commit, stamp_ref_unresolvable, stamp_ref_hash_mismatch,
    stamp_ref_new_ids_named -- so the renderer can tell three previously indistinguishable stale
    causes apart instead of collapsing them into one line.

    Fail-open: any parse/IO error returns a non-stale result with reason parse_error.
    Never raises, never changes the preflight exit code.
    """
    try:
        from scripts.contract_rules import parse_yaml  # noqa: PLC0415

        context_text = paths.role("project_context").read_text(encoding="utf-8")
        stamp_match = re.search(r"roadmap_tier_id_set sha256:\s*([a-f0-9]{64})", context_text)
        commit_match = re.search(r"ROADMAP-PLATFORM\.yaml\s*@\s*([0-9a-f]{7,40})", context_text)
        stamp_ref = commit_match.group(1) if commit_match else None
        if not stamp_match:
            return {
                "stale": False,
                "synthesized_hash": None,
                "current_hash": None,
                "new_ids": [],
                "stamp_ref": stamp_ref,
                "reason": "stamp_absent",
                "note": "stamp absent",
            }
        stamped_hash = stamp_match.group(1)

        roadmap = parse_yaml(paths.role("roadmap").read_text(encoding="utf-8"))
        _items = roadmap.get("tier_items", [])
        current_ids = sorted({str(i["id"]) for i in _items if isinstance(i, dict) and "id" in i})
        current_hash = hashlib.sha256("\n".join(current_ids).encode()).hexdigest()

        if current_hash == stamped_hash:
            return {
                "stale": False,
                "synthesized_hash": current_hash,
                "current_hash": current_hash,
                "new_ids": [],
                "stamp_ref": stamp_ref,
                "reason": "ok",
            }

        new_ids: list[str] = []
        if stamp_ref is None:
            reason = "stamp_ref_not_a_commit"
        else:
            reason = "stamp_ref_unresolvable"
            try:
                result = subprocess.run(
                    ["git", "show", f"{stamp_ref}:{paths.role_rel('roadmap')}"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    cwd=str(paths.current().project_root),
                )
                if result.returncode == 0:
                    old_roadmap = parse_yaml(result.stdout) or {}
                    _old_items = old_roadmap.get("tier_items", [])
                    old_ids = sorted({str(i["id"]) for i in _old_items if isinstance(i, dict) and "id" in i})
                    if hashlib.sha256("\n".join(old_ids).encode()).hexdigest() == stamped_hash:
                        new_ids = sorted(set(current_ids) - set(old_ids))
                        reason = "stamp_ref_new_ids_named"
                    else:
                        reason = "stamp_ref_hash_mismatch"
            except Exception:  # noqa: BLE001
                pass

        return {
            "stale": True,
            "synthesized_hash": stamped_hash,
            "current_hash": current_hash,
            "new_ids": new_ids,
            "stamp_ref": stamp_ref,
            "reason": reason,
        }
    except Exception:  # noqa: BLE001
        return {
            "stale": False,
            "synthesized_hash": None,
            "current_hash": None,
            "new_ids": [],
            "stamp_ref": None,
            "reason": "parse_error",
            "note": "parse error",
        }
