"""Unified JSONL read/write for the retired recommendation executor (rec-5868 deletes it).

Recommendation, Decision, RECS_JSONL and DECISIONS_JSONL are re-exported from their live homes
(src/schemas/rec.py, src/schemas/decision.py, scripts/ops_portal/_common.py) for the retired
executor only; live code imports those homes directly.

Centralises all access to logs/.recommendations-log.jsonl and
logs/.execution-plans.jsonl so encoding, atomic writes, and comment-line
handling are consistent across every caller.
"""

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from scripts.ops_portal._common import DECISIONS_JSONL, RECS_JSONL
from scripts.s3_log_store import get_backend, read_jsonl
from src.schemas.decision import DecisionRecord as Decision  # noqa: F401 -- retired-executor re-export
from src.schemas.rec import RecRecord as Recommendation  # noqa: F401 -- retired-executor re-export

logger = logging.getLogger(__name__)


PLANS_JSONL = Path("logs/.execution-plans.jsonl")

# S3 key for recommendations (used when S3_LOG_BUCKET is set)
S3_RECS_KEY = "recommendations/recommendations.jsonl"

# Fields removed from a rec when it is reset to 'open'
_FAILURE_FIELDS = (
    "execution_result",
    "execution_date",
    "execution_branch",
)

# Valid status values for recommendations.
_VALID_STATUSES = {"open", "closed", "failed", "declined", "superseded"}


def load_recommendation(rec_id: str) -> Optional[dict]:
    """Load a recommendation by ID from JSONL.

    Returns the last matching entry (last-wins JSONL append semantics), or
    None if not found or on error.  When a rec is updated via append, the
    last occurrence reflects the most recent state.
    Uses S3 backend when S3_LOG_BUCKET is set, otherwise reads local file.

    Example:
        rec = load_recommendation("rec-001")
        val = rec.get("date") if rec else None
    """
    if get_backend() == "s3":
        entries = read_jsonl(S3_RECS_KEY)
        result = None
        for entry in entries:
            if entry.get("id") == rec_id:
                result = entry
        if result is not None:
            return result
        logger.warning("Recommendation %s not found in S3 JSONL", rec_id)
        return None
    try:
        lines = RECS_JSONL.read_text(encoding="utf-8").splitlines()
        result = None
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if entry.get("id") == rec_id:
                result = entry
        if result is not None:
            return result
        logger.warning("Recommendation %s not found in JSONL", rec_id)
        return None
    except FileNotFoundError:
        logger.error("JSONL file not found at %s", RECS_JSONL)
        return None
    except OSError as e:
        logger.error("Error loading recommendation: %s", e)
        return None


def load_all_recommendations() -> dict[str, dict]:
    """Load all recommendations from JSONL into a dict keyed by id.

    Skips schema comment lines and blank lines.
    Uses S3 backend when S3_LOG_BUCKET is set, otherwise reads local file.

    Returns:
        dict mapping rec ID (e.g. 'rec-009') to full entry dict.
        Returns empty dict if file is missing or unreadable.
    """
    result: dict[str, dict] = {}
    if get_backend() == "s3":
        for entry in read_jsonl(S3_RECS_KEY):
            rec_id = entry.get("id")
            if rec_id:
                result[rec_id] = entry
        return result
    try:
        lines = RECS_JSONL.read_text(encoding="utf-8").splitlines()
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            rec_id = entry.get("id")
            if rec_id:
                result[rec_id] = entry
    except FileNotFoundError:
        logger.warning("JSONL file not found: %s", RECS_JSONL)
    except OSError as e:
        logger.error("Error reading JSONL: %s", e)
    return result


def update_recommendation_status(rec_id: str, updates: dict) -> bool:
    """Merge update fields into an existing recommendation via the ops data portal.

    Delegates to scripts.ops_data_portal.update_rec() which handles
    DynamoDB-allocated IDs, Pydantic validation, OpsWriter S3 staging, and
    local JSONL write-through in one atomic operation.

    Args:
        rec_id: Recommendation ID to update (e.g., 'rec-042')
        updates: Fields to merge into the existing entry

    Returns:
        True on success, False on error.

    Raises:
        ValueError: If 'status' in updates is not a valid status value.
        ValidationError: If the merged record fails schema validation.
    """
    from scripts.ops_data_portal import update_rec  # noqa: PLC0415

    return update_rec(rec_id, updates)


def _reset_rec_status(rec_id: str) -> None:
    """Reset a rec's status back to 'open', removing execution failure fields.

    Called by --restart so a previously-failed rec is eligible again.
    Delegates to scripts.ops_data_portal.update_rec() for centralised write path.
    Silently skips on error (best-effort for restart flow).
    """
    from scripts.ops_data_portal import update_rec  # noqa: PLC0415

    reset_updates: dict = {"status": "open"}
    for f in _FAILURE_FIELDS:
        reset_updates[f] = None  # writer last-wins; None fields clear them in the warehouse

    try:
        update_rec(rec_id, reset_updates)
        logger.info("[RESTART] Reset %s status to 'open' via portal", rec_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[RESTART] Could not reset status for %s: %s", rec_id, exc)


def get_next_rec_id() -> str:  # pragma: no cover
    """DEPRECATED: Use scripts.ops_data_portal.file_rec() which allocates IDs via DynamoDB.

    Local ID allocation from scanning JSONL is unsafe in multi-agent environments
    and has been replaced by DynamoDB atomic counters. This function raises a
    DeprecationWarning and falls back to the portal.

    Raises:
        DeprecationWarning: Always. Indicates a caller still using the old path.
    """
    import warnings  # noqa: PLC0415

    warnings.warn(
        "get_next_rec_id() is deprecated and disabled (Decision 84 I-2): the ducklake_writer "
        "allocates ids atomically with the insert. Use scripts.ops_data_portal.file_rec().",
        DeprecationWarning,
        stacklevel=2,
    )
    raise RuntimeError(
        "get_next_rec_id() is retired (Decision 84 I-2): client-side id allocation is forbidden -- "
        "the ducklake_writer owns the rec-NNN keyspace. File via ops_data_portal.file_rec()."
    )


def _create_postmortem_recommendation(failed_rec_id: str, branch: str, ci_attempts: int) -> None:
    """Create a postmortem recommendation for an executor failure via the ops data portal.

    Deduplicates: if an open postmortem for failed_rec_id already exists in the
    local JSONL, updates its context with an incremented attempt counter instead
    of filing a new record.

    Args:
        failed_rec_id: The rec that failed (included in the postmortem title).
        branch: The feature branch that was cleaned up after the failure.
        ci_attempts: Number of CI fix attempts that were made before giving up.
    """
    from scripts.ops_data_portal import find_open_postmortem_for  # noqa: PLC0415

    existing = find_open_postmortem_for(failed_rec_id)
    if existing:
        from scripts.ops_data_portal import update_rec  # noqa: PLC0415

        now_iso = datetime.now(timezone.utc).isoformat()
        ctx = existing.get("context", "")
        attempt_count = ctx.count("; attempt ") + 2
        try:
            update_rec(
                existing["id"],
                {
                    "context": ctx + f"; attempt {attempt_count} at {now_iso}",
                    "last_updated_timestamp": now_iso,
                },
            )
            logger.info("[POSTMORTEM] Deduped: updated existing %s for %s", existing["id"], failed_rec_id)
        except Exception as exc:  # noqa: BLE001
            logger.error("[POSTMORTEM] Failed to update existing postmortem %s: %s", existing["id"], exc)
        return

    from scripts.ops_data_portal import file_rec  # noqa: PLC0415

    postmortem_fields: dict = {
        "title": f"Investigate executor failure for {failed_rec_id}",
        "source": "executor-postmortem",
        "effort": "S",
        "priority": "High",
        "status": "open",
        "automatable": False,
        "risk": "low",
        "file": "scripts/execute_recommendation.py",
        "context": (
            f"Executor failed to complete {failed_rec_id} after {ci_attempts} CI fix attempt(s). "
            f"Feature branch {branch} was cleaned up. "
            "Review logs/transcripts/ for detailed failure context."
        ),
        "acceptance": (
            f"grep -q '{failed_rec_id}' logs/.recommendations-log.jsonl "
            "&& grep -q '\"source\"' logs/.recommendations-log.jsonl"
        ),
    }

    try:
        new_id = file_rec(postmortem_fields)
        logger.info("[POSTMORTEM] Created %s: investigate failure for %s", new_id, failed_rec_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("[POSTMORTEM] Failed to file postmortem rec: %s", exc)


def _atomic_write(path: Path, content: str) -> None:
    """Write content to path atomically via a temp file.

    Uses explicit ``newline='\\n'`` to prevent \\r\\n on Windows.
    Ensures the file ends with a single newline.
    Retries up to 3 times on Windows file-in-use errors.
    """
    if not content.endswith("\n"):
        content += "\n"
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(content, encoding="utf-8", newline="\n")
        for attempt in range(3):
            try:
                tmp.replace(path)
                return
            except PermissionError as e:
                if attempt < 2:
                    time.sleep(0.05)
                else:
                    raise OSError(f"Failed to replace {path} after 3 attempts: {e}") from e
    except OSError:
        if tmp.exists():
            tmp.unlink()
        raise


_DECISION_ID_RE = re.compile(r"^dec-\d+$")


def load_decision(decision_id: str | int) -> Optional[dict]:
    """Load a decision by id (dec-NNN) or legacy int from DECISIONS_JSONL.

    Resolves either form to the same row. Returns the last matching entry
    (last-wins JSONL append semantics), or None if not found.
    """
    if isinstance(decision_id, int):
        target_id = f"dec-{decision_id:03d}"
    else:
        s = str(decision_id).strip()
        if _DECISION_ID_RE.match(s):
            target_id = s
        else:
            try:
                target_id = f"dec-{int(s):03d}"
            except ValueError:
                target_id = s
    result: Optional[dict] = None
    try:
        lines = DECISIONS_JSONL.read_text(encoding="utf-8").splitlines()
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if entry.get("id") == target_id:
                result = entry
        return result
    except FileNotFoundError:
        logger.warning("Decisions JSONL not found at %s", DECISIONS_JSONL)
        return None
    except OSError as e:
        logger.error("Error loading decision: %s", e)
        return None


def load_all_decisions() -> dict[str, dict]:
    """Load all decisions from DECISIONS_JSONL into a dict keyed by id.

    Uses last-wins semantics: if the same id appears multiple times, the last
    occurrence (most recent SCD2 append) is kept. Returns empty dict if file
    is missing or unreadable.
    """
    result: dict[str, dict] = {}
    try:
        lines = DECISIONS_JSONL.read_text(encoding="utf-8").splitlines()
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            dec_id = entry.get("id")
            if dec_id:
                result[dec_id] = entry
    except FileNotFoundError:
        logger.warning("Decisions JSONL not found: %s", DECISIONS_JSONL)
    except OSError as e:
        logger.error("Error reading decisions JSONL: %s", e)
    return result
