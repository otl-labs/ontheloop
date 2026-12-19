"""The taxonomy's shipped and instance parts combine into one view (rec-6310)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.ci_rca import taxonomy as tx

_SHIPPED = {
    "schema_version": 1,
    "taxonomy_version": 1,
    "failure_categories": ["code_regression", "unknown"],
    "function_to_category": {"validate_a": "code_regression"},
    "log_pattern_to_category": [{"pattern": "boom", "category": "code_regression", "check_name": "boom"}],
}
_INSTANCE = {
    "function_to_category": {"validate_b": "code_regression"},
    "step_name_to_category": {"Step": "code_regression"},
    "workflows": {"CI": {"tier": "CI", "ci_rca": "watched", "owner": "platform", "rationale": "r"}},
}


def _write(path: Path, data: dict) -> Path:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_combined_view_merges_parts(tmp_path: Path) -> None:
    shipped, instance = _write(tmp_path / "s.yaml", _SHIPPED), _write(tmp_path / "i.yaml", _INSTANCE)
    view = tx.load_taxonomy(shipped, instance_path=instance)
    assert view["function_to_category"] == {"validate_a": "code_regression", "validate_b": "code_regression"}
    assert view["step_name_to_category"] == _INSTANCE["step_name_to_category"]
    assert view["workflows"] == _INSTANCE["workflows"]
    assert view["failure_categories"] == _SHIPPED["failure_categories"]


def test_key_in_both_parts_is_refused(tmp_path: Path) -> None:
    shipped = _write(tmp_path / "s.yaml", _SHIPPED)
    instance = _write(tmp_path / "i.yaml", {"function_to_category": {"validate_a": "unknown"}})
    with pytest.raises(ValueError, match="both parts"):
        tx.load_taxonomy(shipped, instance_path=instance)


def test_instance_key_outside_the_three_maps_is_refused(tmp_path: Path) -> None:
    shipped = _write(tmp_path / "s.yaml", _SHIPPED)
    instance = _write(tmp_path / "i.yaml", {"failure_categories": ["x"]})
    with pytest.raises(ValueError, match="outside"):
        tx.load_taxonomy(shipped, instance_path=instance)


def test_shipped_part_loads_alone(tmp_path: Path) -> None:
    view = tx.load_taxonomy(tx.taxonomy_path(), instance_path=tmp_path / "absent.yaml")
    assert view["workflows"] == {} and view["step_name_to_category"] == {}
    declared = set(view["failure_categories"])
    assert set(view["function_to_category"].values()) <= declared
    assert {e["category"] for e in view["log_pattern_to_category"]} <= declared


def test_explicit_path_is_one_complete_file(tmp_path: Path) -> None:
    complete = {**_SHIPPED, "workflows": {}}
    view = tx.load_taxonomy(_write(tmp_path / "c.yaml", complete))
    assert view == complete


def test_missing_required_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing required keys"):
        tx.load_taxonomy(_write(tmp_path / "c.yaml", {"function_to_category": {}}))


def test_real_parts_combine_to_the_classifier_view() -> None:
    tx._TAXONOMY_CACHE = None
    try:
        validate = tx.classify_failure("Failed checks:\n  - validate_sloc_limits\n")
        ci_guard = tx.classify_failure("Failed checks:\n  - validate_ci_rca_taxonomy\n")
        tier = tx.resolve_workflow_tier("CI")
    finally:
        tx._TAXONOMY_CACHE = None
    assert validate[0] == "sloc_violation" and validate[1] == "validate_sloc_limits"
    assert ci_guard[1] == "validate_ci_rca_taxonomy"
    assert tier == "CI"


def test_a_non_mapping_map_key_is_refused(tmp_path: Path) -> None:
    shipped = _write(tmp_path / "s.yaml", _SHIPPED)
    instance = _write(tmp_path / "i.yaml", {"step_name_to_category": ["not", "a", "mapping"]})
    with pytest.raises(ValueError, match="must be a mapping in both parts"):
        tx.load_taxonomy(shipped, instance_path=instance)
