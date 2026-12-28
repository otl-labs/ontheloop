"""validate_actions_capacity (rec-5022): the contract's cross-reference and closed-set rules."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.contracts.validate_actions_capacity import validate_actions_capacity
from scripts.ops_portal import source_registry

LABEL = "Actions capacity contract"
REAL = Path(__file__).resolve().parents[3]


def _write_project(root: Path, cap: int | None = 20) -> None:
    lines = ["schema_version: 1"]
    if cap is not None:
        lines += ["ports:", "  verdict_plane:", "    github_actions:", f"      concurrent_job_cap: {cap}"]
    (root / "ontheloop").mkdir(parents=True, exist_ok=True)
    (root / "ontheloop/project.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _tree(tmp_path: Path, edit: Callable[[dict[str, Any]], None] | None = None, cap: int | None = 20) -> Path:
    for rel in (
        "docs/ROADMAP-PLATFORM.yaml",
        "docs/ROADMAP-PLATFORM-ARCHIVE.yaml",
        *source_registry.part_rels(),
    ):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REAL / rel, dest)
    shutil.copytree(REAL / ".github/workflows", tmp_path / ".github/workflows", dirs_exist_ok=True)
    raw = yaml.safe_load((REAL / "docs/contracts/actions-capacity.yaml").read_text(encoding="utf-8"))
    if edit:
        edit(raw)
    out = tmp_path / "docs/contracts/actions-capacity.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(raw), encoding="utf-8")
    _write_project(tmp_path, cap)
    return tmp_path


def _real_row_count() -> int:
    raw = yaml.safe_load((REAL / "docs/contracts/actions-capacity.yaml").read_text(encoding="utf-8"))
    return len(raw["ledger"]["rows"])


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    validate_actions_capacity(failed, root)
    return failed


def test_real_contract_passes_and_declares_examined(tmp_path: Path) -> None:
    failed: list[str] = []
    validate_actions_capacity(failed)
    assert (
        failed == []
        and registry._CURRENT_DECLARATION.kind == "examined"
        and registry._CURRENT_DECLARATION.count == _real_row_count()
    )
    assert _run(_tree(tmp_path)) == []


def test_rejects_unknown_unit(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, lambda r: r["ledger"]["rows"][0].__setitem__("unit", "per_hour"))) == [LABEL]
    assert _run(_tree(tmp_path / "b", lambda r: r["ledger"]["rows"][0].__setitem__("source", "guess"))) == [LABEL]


def test_rejects_missing_analog_job(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, lambda r: r["ledger"]["rows"][1].__setitem__("analog", []))) == [LABEL]
    assert _run(_tree(tmp_path / "b", lambda r: r["ledger"]["rows"][0].__setitem__("job_minutes_per_unit", None))) == [LABEL]


def test_rejects_missing_workflow_or_job(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(
        _tree(tmp_path, lambda r: r["trigger"]["queue_p90"]["job"].__setitem__("workflow", ".github/workflows/nope.yml"))
    )
    assert _run(_tree(tmp_path / "b", lambda r: r["trigger"]["queue_p90"]["job"].__setitem__("job", "renamed-job"))) == [LABEL]
    root = _tree(tmp_path / "c")
    ci = root / ".github/workflows/ci.yml"
    doc = yaml.safe_load(ci.read_text(encoding="utf-8"))
    doc["jobs"]["main-validate"]["name"] = "Main validate"
    ci.write_text(yaml.safe_dump(doc), encoding="utf-8")
    capsys.readouterr()
    assert _run(root) == [LABEL] and "display name" in capsys.readouterr().out


def test_rejects_threshold_at_or_above_cap(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, cap=16)) == [LABEL]
    assert _run(_tree(tmp_path / "b", cap=17)) == []


def test_reports_an_absent_cap_setting(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(_tree(tmp_path, cap=None)) == [LABEL]
    out = capsys.readouterr().out
    assert "ports.verdict_plane.github_actions.concurrent_job_cap" in out and "ontheloop/project.yaml" in out


def test_rejects_duplicate_ids(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, lambda r: r["ledger"]["rows"][1].__setitem__("id", r["ledger"]["rows"][0]["id"]))) == [LABEL]


def test_rejects_bad_item_id(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, lambda r: r["ledger"]["rows"][0].__setitem__("items", ["T99.99"]))) == [LABEL]


def test_rejects_unregistered_alarm_source(tmp_path: Path) -> None:
    assert _run(_tree(tmp_path, lambda r: r["alarm"].__setitem__("source", "not_a_registered_source"))) == [LABEL]


def test_live_signal_job_is_checked(tmp_path: Path) -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["ledger"]["rows"][0]["live_signal"] = {"workflow": ".github/workflows/ci.yml", "job": "no-such-job"}

    assert _run(_tree(tmp_path, edit)) == [LABEL]


def test_unparseable_workflow_and_missing_archive_are_findings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)
    (root / "docs/ROADMAP-PLATFORM-ARCHIVE.yaml").unlink()
    (root / ".github/workflows/ci.yml").write_text("jobs: [unclosed", encoding="utf-8")
    capsys.readouterr()
    assert _run(root) == [LABEL]
    assert "not parseable" in capsys.readouterr().out


def test_unloadable_contract_fails_and_declares_skipped(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "docs/contracts/actions-capacity.yaml").write_text("cap: {surprise: 1}\n", encoding="utf-8")
    assert _run(root) == [LABEL]
    assert registry._CURRENT_DECLARATION.kind == "skipped"


def test_added_ledger_row_passes_and_is_counted(tmp_path: Path) -> None:
    text = (REAL / "docs/contracts/actions-capacity.yaml").read_text(encoding="utf-8")
    picked = next((f for f in sorted((REAL / ".github/workflows").glob("*.yml")) if f.name not in text), None)
    assert picked is not None, "no workflow left that the contract does not already name"
    base = _real_row_count()
    row = {
        "id": "growth-probe",
        "items": ["rec-5294"],
        "unit": "per_merge",
        "source": "assumed",
        "job_minutes_per_unit": 1.0,
        "basis": "growth probe",
        "live_signal": {"workflow": f".github/workflows/{picked.name}", "job": "*"},
    }
    root = _tree(tmp_path, lambda r: r["ledger"]["rows"].append(row))
    assert _run(root) == []
    assert registry._CURRENT_DECLARATION.kind == "examined" and registry._CURRENT_DECLARATION.count == base + 1
