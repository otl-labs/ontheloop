"""Room for the next rows of the release classification: the contract (rec-6460) and its rows file (rec-6719)."""

from __future__ import annotations

import yaml

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.checks.structural._byte_budget import byte_limit
from scripts.checks.structural._classify import compose, effective_lines, iter_measured_files
from scripts.paths import role

WHY = "x" * 120
SUMMARY = "x" * 160
NEW_ROWS = (
    f"  docs/contracts/{'x' * 40}.yaml: {{split: [release_schema_defaults, repository_only], rec: rec-00000}}\n"
    f'  scripts/checks/contracts/{"x" * 40}.py: {{repository_only: repository_instance_data, why: "{WHY}"}}\n'
)
NEW_LOG_ROW = f'  - {{date: "2026-01-01", semantic_break: false, change_class: field_add, summary: "{SUMMARY}"}}\n'


def _contracts() -> tuple[dict, dict]:
    classes = yaml.safe_load(role("structural_size_classes").read_text(encoding="utf-8"))
    budgets = compose(classes, yaml.safe_load(role("structural_size_budgets").read_text(encoding="utf-8")))
    return next(r for r in budgets["classes"] if r["slug"] == "contracts"), budgets


def test_release_classification_has_byte_room_for_new_rows() -> None:
    row, budgets = _contracts()
    limit = byte_limit(release_table.CONTRACT_REL, row, budgets)
    assert limit is not None
    grown = (_common.ROOT / release_table.CONTRACT_REL).read_text(encoding="utf-8") + NEW_ROWS + NEW_LOG_ROW
    assert len(grown.encode("utf-8")) <= limit, "split off a second subject (Decision 275 cl.3) before adding rows"
    assert effective_lines(grown) <= row["limit"]


def test_the_rows_file_has_the_contracts_limits_and_room_for_new_rows() -> None:
    row, budgets = _contracts()
    assert dict(iter_measured_files()).get(release_table.ROWS_REL) == "contracts"
    limit = byte_limit(release_table.ROWS_REL, row, budgets)
    assert limit == row["max_bytes"]
    grown = (_common.ROOT / release_table.ROWS_REL).read_text(encoding="utf-8") + NEW_ROWS
    assert len(grown.encode("utf-8")) <= limit, "use directory defaults or shorter reasons (Decision 327 cl.3) first"
    assert effective_lines(grown) <= row["limit"]


def test_each_path_is_written_once() -> None:
    table = release_table.load()
    assert "reasons" not in table.data
    assert any(r.reason is not None for r in table.files.values())
    assert any(r.reason is not None for r in table.directories.values())
