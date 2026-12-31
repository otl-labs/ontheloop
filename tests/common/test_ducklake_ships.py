"""The DuckLake modules a release holds import none that stay here: the table classifier ships, maintenance does not."""

from __future__ import annotations

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

_PREFIX = "src.common.ducklake_"


@pytest.mark.parametrize(
    ("module", "bucket"),
    [
        ("maintenance_scope", "core_engine"),
        ("partition_layout", "core_engine"),
        ("telemetry_provision", "core_engine"),
        ("control_health", "repository_only"),
        ("current_compaction", "repository_only"),
        ("gc_verification", "repository_only"),
    ],
)
def test_the_classifier_ships_and_the_maintenance_passes_stay(module: str, bucket: str) -> None:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve(f"src/common/ducklake_{module}.py")
    assert row is not None and (row.kind, row.bucket) == ("bucket", bucket)


def test_no_shipped_code_imports_a_ducklake_module_that_stays_here() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert any(target.startswith(_PREFIX) for target in side.imports["src.common.ducklake_partition_layout"])
    assert sorted(edge for edge in side.edges if edge[1].startswith(_PREFIX)) == []
