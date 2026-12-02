"""Lambda handler: Findings processor.

Triggered by S3 ObjectCreated events on the ``agents/`` prefix. Unions all agent findings into
``findings/unified.jsonl`` and routes priority-queue entries to ``priority-queue/.priority-queue.jsonl``.

The rec-append step (a model comparison against existing recommendations, then an append) is retired
(rec-5867, Decision 61); T4.12 cB is the successor that turns findings into recs through the log-rec verb.
The result keeps its constant ``new_rec_count``, ``duplicate_count`` and ``skipped_comparison`` keys because
the deploy-prod-lambdas smoke asserts them.

Environment variables
---------------------
S3_LOG_BUCKET          : S3 bucket name (e.g. ``agent-platform-data-lake``).

S3 key layout
-------------
agents/{name}/{timestamp}.jsonl   <- raw per-agent findings (input)
findings/unified.jsonl            <- union of all findings (output)
priority-queue/.priority-queue.jsonl  <- priority-queue entries (output)
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_UNIFIED_KEY = "findings/unified.jsonl"
_PRIORITY_QUEUE_KEY = "priority-queue/.priority-queue.jsonl"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda entry point triggered by S3 ObjectCreated events.

    Unions all ``agents/*/...`` findings into ``findings/unified.jsonl`` and routes
    ``priority-queue-entry`` findings to the priority queue key.

    Args:
        event: S3 event payload (unused).
        context: Lambda context object (unused).

    Returns:
        Summary dict with ``unified_count``, ``new_rec_count``, ``duplicate_count``,
        ``queue_entries_written`` and ``skipped_comparison``.
    """
    from scripts.s3_log_store import overwrite_jsonl, read_all_agent_findings

    all_findings = read_all_agent_findings()
    logger.info("Step 1: read %d total findings from agents/*", len(all_findings))

    queue_entries = [f for f in all_findings if f.get("type") == "priority-queue-entry"]
    all_findings = [f for f in all_findings if f.get("type") != "priority-queue-entry"]
    if queue_entries:
        overwrite_jsonl(_PRIORITY_QUEUE_KEY, queue_entries)
        logger.info("Wrote %d priority queue entries to S3", len(queue_entries))
    else:
        logger.info("No priority queue entries found")

    bucket = os.environ.get("S3_LOG_BUCKET", "").strip()
    if bucket:
        try:
            import boto3

            s3 = boto3.client("s3", region_name="eu-west-2")
            body = "\n".join(json.dumps(f, ensure_ascii=False) for f in all_findings)
            if all_findings:
                body += "\n"
            s3.put_object(Bucket=bucket, Key=_UNIFIED_KEY, Body=body.encode("utf-8"))
            logger.info("Wrote unified findings to s3://%s/%s", bucket, _UNIFIED_KEY)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to write unified.jsonl: %s", exc)
    else:
        from scripts.s3_log_store import _LOGS_DIR

        unified_path = _LOGS_DIR / _UNIFIED_KEY
        unified_path.parent.mkdir(parents=True, exist_ok=True)
        with open(unified_path, "w", encoding="utf-8") as fh:
            for finding in all_findings:
                fh.write(json.dumps(finding, ensure_ascii=False) + "\n")

    logger.info("findings_processor: rec-append step retired (rec-5867); successor is T4.12 cB")
    return {
        "unified_count": len(all_findings),
        "new_rec_count": 0,
        "duplicate_count": 0,
        "queue_entries_written": len(queue_entries),
        "skipped_comparison": True,
    }
