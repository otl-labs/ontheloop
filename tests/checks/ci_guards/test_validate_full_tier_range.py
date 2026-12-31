"""Mirror test for scripts/checks/ci_guards/validate_full_tier_range.py (Class D evaluator, Decision 168)."""

from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path
from unittest.mock import patch

import pytest

import scripts.checks._common as _common
from scripts.checks import registry
from scripts.checks.ci_guards import validate_full_tier_range as v
from scripts.ops_portal import source_registry
from scripts.paths import role_rel

REAL_ROOT = Path(__file__).resolve().parents[3]
CONTRACT = Path("docs/contracts/full-tier-range.yaml")
TAXONOMY = Path(role_rel("ci_rca_taxonomy_instance"))
SHIPPED_SOURCES, SOURCES = map(Path, source_registry.part_rels())
LABEL = "Full-tier range contract"


def _tree(
    tmp_path: Path,
    contract_edit: tuple[str, str] | None = None,
    taxonomy_edit: tuple[str, str] | None = None,
) -> Path:
    for rel, edit in ((CONTRACT, contract_edit), (TAXONOMY, taxonomy_edit), (SHIPPED_SOURCES, None), (SOURCES, None)):
        text = (REAL_ROOT / rel).read_text(encoding="utf-8")
        if edit:
            assert edit[0] in text
            text = text.replace(*edit)
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    with patch.object(_common, "ROOT", root):
        v.validate_full_tier_range(failed)
    return failed


def test_live_tree_is_green() -> None:
    failed: list[str] = []
    v.validate_full_tier_range(failed)
    assert failed == []


def test_tmp_copy_is_green(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path)) == []


def test_renamed_variable_is_red(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, ("FULL_TIER_PREV:", "FULL_TIER_PREVIOUS:"))) == [LABEL]


def test_fingerprint_sibling_tuple_drift_is_red(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(v.fingerprint, "FULL_TIER_SIBLING_SLUGS", ("ci",))
    assert _run(_tree(tmp_path)) == [LABEL]


def test_extra_contract_sibling_slug_is_red(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, ("slugs: [ci, main_canary]", "slugs: [ci, main_canary, rec_autoclose]"))) == [LABEL]


def test_sibling_slug_missing_from_taxonomy_is_red(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, taxonomy_edit=("  Main Canary:\n    tier: CI", "  Main Canary:\n    tier: not_a_gate"))) == [
        LABEL
    ]


def test_job_name_drift_is_red(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, ("job: main-validate", "job: main-validation"))) == [LABEL]


def test_step_name_drift_is_red(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, ('step: "Validate full tier', 'step: "Validate the full tier'))) == [LABEL]


def test_missing_contract_is_red(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / CONTRACT).unlink()
    assert _run(root) == [LABEL]


def test_registered_in_fast_tier() -> None:
    assert "validate_full_tier_range" in [step.name for step in registry.pre_sequence()]
    assert registry.resolve("validate_full_tier_range") is v.validate_full_tier_range


def test_non_mapping_contract_is_red(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / CONTRACT).write_text("- a\n- b\n", encoding="utf-8")
    assert _run(root) == [LABEL]


def test_trailer_census_marker_drift_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path, ('deferred: "TRAILER-RANGE DEFERRED"', 'deferred: "TRAILER-RANGE HELD"'))
    assert _run(root) == [LABEL]


def test_missing_trailer_census_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    text = (root / CONTRACT).read_text(encoding="utf-8")
    (root / CONTRACT).write_text(text.replace("trailer_census:", "trailer_census_removed:"), encoding="utf-8")
    assert _run(root) == [LABEL]


def test_vehicle_drift_is_red(tmp_path: Path) -> None:
    edits = [
        ("  group: main-pipeline", "  group: main-pipe"),
        ("    artifact: full-tier-range", "    artifact: full-tier-rec"),
        ("    env: FULL_TIER_RANGE_RECORD", "    env: FULL_TIER_RECORD"),
        ("    source: full_tier_batch_alarm", "    source: full_tier_alarm"),
        ("classes: [batch_aborted, last_green_stale]", "classes: [batch_aborted]"),
        ("stale_after_hours: 6", "stale_after_hours: 5"),
        ("stale_after_hours: 6", "stale_after_hours: '6'"),
        ("fields: [head, prev,", "fields: [prev, head,"),
    ]
    for i, edit in enumerate(edits):
        assert _run(_tree(tmp_path / str(i), edit)) == [LABEL], edit


def test_vehicle_reordered_classes_pass(tmp_path: Path) -> None:
    edit = ("classes: [batch_aborted, last_green_stale]", "classes: [last_green_stale, batch_aborted]")
    assert _run(_tree(tmp_path, edit)) == []


def test_vehicle_source_absent_from_registry_is_red(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    text = (root / SOURCES).read_text(encoding="utf-8")
    (root / SOURCES).write_text(text.replace("canonical_id: full_tier_batch_alarm", "canonical_id: other"), encoding="utf-8")
    assert _run(root) == [LABEL]


def test_missing_vehicle_is_red(tmp_path: Path) -> None:
    edits = [
        ("\nvehicle:\n", "\nvehicle_removed:\n"),
        ("\nvehicle:\n  group: main-pipeline", "\nvehicle: []\n_x:\n  group: main-pipeline"),
        ("  record:\n    artifact:", "  record: 1\n  _r:\n    artifact:"),
        ("  alarms:\n    source:", "  alarms: 1\n  _a:\n    source:"),
        ("classes: [batch_aborted, last_green_stale]", "classes:"),
        ("classes: [batch_aborted, last_green_stale]", "classes: 7"),
    ]
    for i, edit in enumerate(edits):
        assert _run(_tree(tmp_path / str(i), edit)) == [LABEL], edit


def test_unreadable_source_registry_is_red(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / SOURCES).unlink()
    assert _run(root) == [LABEL]


def test_malformed_source_registry_is_red(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / SOURCES).write_text("entries: [unclosed\n", encoding="utf-8")
    assert _run(root) == [LABEL]


def test_list_valued_source_is_red_not_a_crash(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, ("    source: full_tier_batch_alarm", "    source: [full_tier_batch_alarm]"))) == [LABEL]


def test_pre_globs_name_the_instance_role() -> None:
    entry = registry._ALL_ENTRIES["validate_full_tier_range"]
    globs = registry.entry_globs(entry) or ()
    assert role_rel("ci_rca_taxonomy_instance") in globs
    assert not any("ci_rca_taxonomy" in g for g in globs)


def test_pre_globs_wake_on_the_source_registry() -> None:
    globs = registry.entry_globs(registry._ALL_ENTRIES["validate_full_tier_range"]) or ()
    for path in (*source_registry.part_rels(), "scripts/ops_portal/source_registry.py"):
        assert any(fnmatch(path, glob) for glob in globs), path
