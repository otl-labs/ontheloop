"""Shared identifier/path guards for the ducklake_maintenance Lambda (Decision 204 extraction; the metric emitter
and DATA_PATH joined them when control_health/catalog_stats moved to health_actions.py).

EXTENSION_DIRECTORY and _require_identifier (+ its regex) moved here out of handler.py so
partition_actions.py can use them without an import cycle: handler.py imports partition_actions
for its dispatch entries, so partition_actions.py can never import handler.py back (Decision 80
acyclic-import discipline). handler.py re-binds both moved names from here, so its existing tests
and callers are unaffected. Also carries a NEW s3:// data_path guard used only by
partition_actions.py -- handler.py's own per-action inline data_path guards are unchanged.
"""

from __future__ import annotations

import os
import re
from typing import Any

from src.common import catalog_dr
from src.common import ducklake_maintenance as maint
from src.common import ducklake_runtime as rt

EXTENSION_DIRECTORY = os.environ.get("DUCKLAKE_EXTENSION_DIRECTORY", rt.LAMBDA_EXTENSION_DIRECTORY)

# T2.26: control_health is read-mostly (asserts invariants, never mutates), so -- unlike the
# production-destructive/operational actions, which all REQUIRE an explicit event data_path
# (no-arg invokes refused, Decision 84/81) -- it may fall back to an env-pinned production default
# so a scheduled EventBridge target's static input (or a manual smoke invoke) need not repeat it.
DATA_PATH = os.environ.get("DUCKLAKE_DATA_PATH")

# A SQL identifier (meta-schema name) -- guards the few f-string-interpolated DDL sites.
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HOST_RE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")

RESTORE_DRILL_META_SCHEMA = "ducklake_restore_drill"
CANARY_META_SCHEMA = "ducklake_canary_rehearsal"
# The only catalogues catalog_reinit, restore_drill and _drop_meta_schema touch; any other name is refused.
SCRATCH_META_SCHEMAS = frozenset({rt.SMOKE_META_SCHEMA, RESTORE_DRILL_META_SCHEMA, CANARY_META_SCHEMA})


def _require_identifier(name: Any) -> str:
    """Validate *name* is a bare SQL identifier (guards the f-string-interpolated meta-schema DDL)."""
    if not isinstance(name, str) or not _IDENTIFIER_RE.match(name):
        raise rt.DuckLakeRuntimeError(f"invalid SQL identifier {name!r} (expected [A-Za-z_][A-Za-z0-9_]*)")
    return name


def _require_scratch_catalog(meta_schema: Any) -> str:
    """Accept only a name that equals a member of SCRATCH_META_SCHEMAS, exactly and case-sensitively."""
    if not isinstance(meta_schema, str) or meta_schema not in SCRATCH_META_SCHEMAS:
        raise rt.DuckLakeRuntimeError(
            f"{meta_schema!r} is not a scratch catalogue: this function drops or resets only {sorted(SCRATCH_META_SCHEMAS)}"
        )
    return meta_schema


def _branch_dsn(owner_dsn: dict[str, str], branch_host: Any) -> dict[str, str]:
    """The owner DSN pointed at a branch of this project's own database.

    The host must sit in the provider domain the owner DSN names. The proof is channel_binding=require: libpq then never
    sends the password and drops any server that cannot show it holds this role's SCRAM verifier, which a branch
    inherits and another project's database does not.
    """
    labels = str(owner_dsn["host"]).rsplit(".", 2)[-2:]
    domain = "." + ".".join(labels)
    named = len(labels) == 2 and not labels[-1].isdigit()
    if (
        not named
        or not isinstance(branch_host, str)
        or not _HOST_RE.fullmatch(branch_host)
        or not branch_host.endswith(domain)
    ):
        raise catalog_dr.CatalogDrError("clone_catalog: branch_host is not a host of this project's database provider")
    return {**owner_dsn, "host": branch_host, "channel_binding": "require"}


def _require_data_path(value: Any) -> str:
    """Validate *value* is an s3:// data_path URI (guards partition_actions' event parsing)."""
    if not isinstance(value, str) or not value.startswith("s3://"):
        raise rt.DuckLakeRuntimeError(f"invalid data_path {value!r} -- expected an s3:// URI (the production DuckLake path)")
    return value


def _emit_maintenance_metric(
    name: str, value: float, *, profile: str | None = None, dimensions: dict[str, str] | None = None
) -> None:
    namespace = maint.MAINTENANCE_CLOUDWATCH_NAMESPACE
    if dimensions:
        rt.emit_metric(name, value, namespace=namespace, profile=profile, dimensions=dimensions)
    else:
        rt.emit_metric(name, value, namespace=namespace, profile=profile)


# The closed set merge_ops, gc_ops and the breaker sink emit for a non-ops catalog (cardinality bound; the ops series
# stays undimensioned and carries every name).
CATALOG_METRICS = frozenset(
    {
        "MaintenanceBreakerTrip",
        "GcReferencedMissing",
        "GcDeletedSnapshots",
        "GcDeferredFiles",
        "GcDrainCutoffDays",
        "MergeOpsPassFailed",
        "MergeOpsTablesCount",
        "MergeOpsFilesAfterTotal",
        "MergeOpsDurationMs",
        "CatalogFileColumnStatsRows",
        "MergeOpsBacklogCommits",
        "MergeOpsGateUnreadable",
        "MergeOpsGateTriggered",
        "MergeOpsFilesBeforeTotal",
    }
)


def catalog_dimensions(meta_schema: Any) -> dict[str, str] | None:
    """MetaSchema dimension for a non-ops catalog; None for ducklake_ops or anything that is not an identifier."""
    if not isinstance(meta_schema, str) or not _IDENTIFIER_RE.match(meta_schema) or meta_schema == rt.META_SCHEMA:
        return None
    return {"MetaSchema": meta_schema}
