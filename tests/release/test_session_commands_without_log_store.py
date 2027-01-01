"""The session metrics and the plan audit ship without the S3 log store, which stays in this repository."""

from __future__ import annotations

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

STORE = "scripts.s3_log_store"
WRITERS = ("scripts.session.metrics", "scripts.roadmap.plan_audit")


def test_no_shipped_code_imports_the_log_store() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert [name for name in WRITERS if "scripts.session.session_logs" not in side.imports[name]] == []
    assert sorted(edge for edge in side.edges if STORE in edge) == []


def test_the_commands_ship_and_the_store_stays() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    rows = [table.resolve(name.replace(".", "/") + ".py") for name in (*WRITERS, STORE)]
    assert [row and (row.kind, row.bucket) for row in rows] == [
        ("bucket", "core_engine"),
        ("bucket", "core_engine"),
        ("bucket", "repository_only"),
    ]
