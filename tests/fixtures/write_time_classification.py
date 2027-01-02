"""Actions that write no caller row, with why, for test_write_time_enforcement_conformance.py (Decision 210)."""

from __future__ import annotations

NON_ROW_WRITING: dict[str, dict[str, str]] = {
    "src/lambdas/ducklake_writer/handler.py": {
        "attach_check": "probe",
        "create_tables": "provisioning: the smoke pair",
        "write": "the smoke pair's write (ops_smoke_events and the history/current pair carry no row rules)",
        "create_ops_tables": "provisioning, refused for dormant-free tables only; writes no row",
        "idempotency_probe": "probe",
        "partition_probe": "probe",
        "inlining_probe": "probe",
        "inlining": "probe",
        "loudfail_probe": "probe",
        "churn": "load probe on the smoke pair",
        "churn_single": "load probe on the smoke pair",
        "connect_probe": "probe",
        "reset_warm_connection": "maintenance",
        "describe": "read",
    },
    "src/lambdas/ducklake_telemetry_writer/handler.py": {
        "attach_check": "probe",
        "describe": "read",
        "provision_telemetry": "provisioning: tables and counter seeds, no caller row",
        "telemetry_probe": "probe",
        "begin_blobs": "issues claim-check upload grants; writes no row (the row arrives through append_telemetry)",
    },
    "src/lambdas/ducklake_telemetry_reader/handler.py": dict.fromkeys(
        ("attach_check", "describe", "live_columns", "named_read"), "read or probe: the telemetry reader holds no write grant"
    ),
    "src/lambdas/ducklake_telemetry_content_reader/handler.py": dict.fromkeys(
        ("describe", "named_read"), "read: the telemetry content reader holds no write grant"
    ),
    "src/lambdas/ducklake_reader/handler.py": dict.fromkeys(
        (
            "attach_check read_current partition_prune_check write_probe read_ops_current "
            "read_ops_history named_read dq_check live_columns connect_probe reset_warm_connection describe"
        ).split(),
        "read or probe: the reader holds no write grant",
    ),
    "src/lambdas/ducklake_maintenance/handler.py": {
        **dict.fromkeys(
            (
                "catalog_reinit restore_drill merge_ops gc_ops catalog_stats reconcile_columns "
                "clone_catalog control_health reconcile_partitions rewrite_partition_layout "
                "provision_telemetry_login ensure_catalog_indexes restore_rehearsal merge_ops_gated"
            ).split(),
            "maintenance: moves or removes files, writes no caller row",
        ),
        "provision_catalog_owner": "provisioning: owner role and ownership, no row",
        "provision_telemetry_catalog": "provisioning: tables and counter seeds, no caller row",
    },
    "src/lambdas/ducklake_maintenance_smoke/handler.py": dict.fromkeys(
        "merge gc hot_merge breaker_probe create_telemetry_tables".split(),
        "disposable ducklake_smoke catalog maintenance or provisioning, no caller row",
    ),
}
