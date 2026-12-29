"""Tests for scripts/ops_portal/source_registry.py: two files read as one list (rec-6311)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.ops_portal import source_registry
from tests.fixtures.source_registry import write_registry

ROOT = Path(__file__).resolve().parents[2]


def _ids(entries: list) -> list[str]:
    return [entry["canonical_id"] for entry in entries]


def test_parts_read_as_one_list_shipped_first(tmp_path: Path) -> None:
    write_registry(tmp_path, [{"canonical_id": "own"}], shipped=({"canonical_id": "code-review"},))
    assert _ids(source_registry.load_entries(tmp_path)) == ["code-review", "own"]


def test_a_project_without_an_instance_part_reads_the_shipped_part(tmp_path: Path) -> None:
    write_registry(tmp_path, [], shipped=({"canonical_id": "code-review"},)).unlink()
    assert _ids(source_registry.load_entries(tmp_path)) == ["code-review"]


def test_missing_shipped_part_is_an_error(tmp_path: Path) -> None:
    write_registry(tmp_path, [{"canonical_id": "own"}])
    source_registry.part_paths(tmp_path)[0].unlink()
    with pytest.raises(ValueError, match="could not be read or parsed"):
        source_registry.load_entries(tmp_path)


@pytest.mark.parametrize(
    ("text", "expected"), [("entries: [", "read or parsed"), ("- a\n", "no entries"), ("{}\n", "no entries")]
)
@pytest.mark.parametrize("part", [0, 1])
def test_malformed_part_is_an_error(tmp_path: Path, part: int, text: str, expected: str) -> None:
    write_registry(tmp_path, [])
    source_registry.part_paths(tmp_path)[part].write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=expected):
        source_registry.load_entries(tmp_path)


def test_one_id_in_both_parts_is_an_error(tmp_path: Path) -> None:
    write_registry(tmp_path, [{"canonical_id": "manual"}, "junk"], shipped=({"canonical_id": "manual"},))
    with pytest.raises(ValueError, match=r"\['manual'\] stand in both"):
        source_registry.load_entries(tmp_path)


def test_registry_ids_skips_malformed_rows() -> None:
    rows = [{"canonical_id": "a"}, {"canonical_id": "b", "status": "legacy", "joins_to": "a"}, "junk", {"canonical_id": ""}]
    rows.append({"canonical_id": "c", "status": "legacy", "joins_to": 3})
    assert source_registry.registry_ids(rows) == ({"a"}, {"b": "a", "c": None})


def test_this_repository_ships_no_row_of_its_own() -> None:
    """The shipped part stands alone: live rows only, each naming the shipped file, and no join out of the part."""
    assert source_registry.part_rels() == ("config/agents/source_registry.yaml", "ontheloop/agents/source_registry.yaml")
    shipped, instance = source_registry.load_parts(*source_registry.part_paths(ROOT))
    assert shipped and instance
    assert all("shipped_by" in row and "status" not in row and "joins_to" not in row for row in shipped)
    assert not any("shipped_by" in row for row in instance)
    own = {"backlog_health_premise_dead", "ducklake_code_drift", "terraform-plan-review", "canary-persona"}
    assert own <= set(_ids(instance))


def test_old_registry_file_is_gone() -> None:
    assert not (ROOT / "config/agent/data_quality/source_registry.yaml").exists()
    lineage = yaml.safe_load((ROOT / "docs/contracts/source-lineage.yaml").read_text(encoding="utf-8"))
    assert lineage["allowed_values"]["registry_roles"] == list(source_registry.ROLES)
    assert "registry" not in lineage["allowed_values"] and "registry_path" not in lineage["governance"]
