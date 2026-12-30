"""rec-6719: the path tables of the release classification live in one rows file, and every leg still reads them there."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import release_table as rt
from scripts.release import distribution
from tests.fixtures.release_table import CE, RO, amended, judge_with_git, mk

DIRS = {"src/": CE, "tools/": RO}


def test_the_live_rows_live_in_the_rows_file_alone() -> None:
    contract = yaml.safe_load((_common.ROOT / rt.CONTRACT_REL).read_text(encoding="utf-8"))
    rows = yaml.safe_load((_common.ROOT / rt.ROWS_REL).read_text(encoding="utf-8"))
    assert not set(rt.ROW_KEYS) & set(contract) and tuple(rows) == rt.ROW_KEYS
    table = rt.load()
    assert (
        table.rows_apart and list(table.files) == list(rows["files"]) and list(table.directories) == list(rows["directories"])
    )


def test_a_check_gated_on_the_contract_is_gated_on_the_rows_file() -> None:
    gated = [e for e in registry._ALL_ENTRIES.values() if rt.CONTRACT_REL in (e.pre_globs or ())]
    assert {e.name for e in gated} >= {"validate_file_location_roots", "validate_project_configuration"}
    assert [e.name for e in gated if rt.ROWS_REL not in e.pre_globs] == []


def test_a_packaged_data_file_without_a_row_is_sent_to_the_rows_file() -> None:
    table = rt.loads("directories: {pkg/: release_schema_defaults}\n")
    assert f"row in {rt.ROWS_REL}" in str(distribution._cannot_ship("pkg/a.yaml", table))


def test_a_logged_row_change_and_an_unchanged_move_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = mk(DIRS, {}, amendment_log=amended("rec-1: seeded."))
    head = mk({**DIRS, "src/": "optional_profile"}, {}, amendment_log=amended("rec-2: src/ is optional.", "rec-1: seeded."))
    for name, text in (("logged", head), ("moved", base)):
        root = tmp_path / name
        root.mkdir()
        assert judge_with_git(root, monkeypatch, base, text, base_apart=False) == [], name


@pytest.mark.parametrize("base_apart", [False, True])
def test_the_base_legs_read_the_base_rows_in_both_layouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_apart: bool
) -> None:
    split = {"src/a.py": {"split": [CE, RO], "rec": "rec-9"}}
    head = mk({"src/": RO, "tools/": RO}, {}, amendment_log=amended("rec-2: a change."))
    (tmp_path / "d").mkdir()
    failed = judge_with_git(tmp_path / "d", monkeypatch, mk(DIRS, {}, amendment_log=amended()), head, base_apart=base_apart)
    assert len(failed) == 1 and "demoted" in failed[0] and "src/ (1 path(s)" in failed[0]
    head = mk(DIRS, split, pins={"split_max": 1, "candidate_max": 0}, amendment_log=amended("rec-2: a change."))
    (tmp_path / "p").mkdir()
    failed = judge_with_git(tmp_path / "p", monkeypatch, mk(DIRS, {}, amendment_log=amended()), head, base_apart=base_apart)
    assert len(failed) == 1 and "src/a.py (split naming rec-9)" in failed[0]
