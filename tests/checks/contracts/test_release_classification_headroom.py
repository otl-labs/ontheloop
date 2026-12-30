"""Acceptance test for rec-6460: docs/contracts/release-classification.yaml has room for its next rows."""

from __future__ import annotations

import yaml

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.checks.structural._byte_budget import byte_limit
from scripts.checks.structural._classify import compose, effective_lines
from scripts.paths import role

WHY = "x" * 120
SUMMARY = "x" * 160
NEW_ROWS = (
    f"  docs/contracts/{'x' * 40}.yaml: {{split: [release_schema_defaults, repository_only], rec: rec-00000}}\n"
    f'  scripts/checks/contracts/{"x" * 40}.py: {{repository_only: repository_instance_data, why: "{WHY}"}}\n'
    f'  - {{date: "2026-01-01", semantic_break: false, change_class: field_add, summary: "{SUMMARY}"}}\n'
)


def test_release_classification_has_byte_room_for_new_rows() -> None:
    classes = yaml.safe_load(role("structural_size_classes").read_text(encoding="utf-8"))
    budgets = compose(classes, yaml.safe_load(role("structural_size_budgets").read_text(encoding="utf-8")))
    row = next(r for r in budgets["classes"] if r["slug"] == "contracts")
    limit = byte_limit(release_table.CONTRACT_REL, row, budgets)
    assert limit is not None
    text = (_common.ROOT / release_table.CONTRACT_REL).read_text(encoding="utf-8")
    grown = text + NEW_ROWS
    assert len(grown.encode("utf-8")) <= limit, (
        "move destinations to a sibling contract (Decision 275 cl.3) before adding rows"
    )
    assert effective_lines(grown) <= row["limit"]


def test_each_path_is_written_once() -> None:
    table = release_table.load()
    assert "reasons" not in table.data
    assert any(r.reason is not None for r in table.files.values())
    assert any(r.reason is not None for r in table.directories.values())
