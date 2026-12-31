"""Mirror test for validate_plan_item_outcomes (Decision 131; rec-5990)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

from scripts.checks.roadmap import _manifest
from scripts.checks.roadmap import validate_plan_item_outcomes as module
from scripts.checks.roadmap.validate_plan_item_outcomes import plan_needs_ledger, validate_plan_item_outcomes
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project

_REPO = Path(__file__).resolve().parents[3]
_SCHEDULED = "on:\n  schedule:\n    - cron: '5 * * * *'\njobs: {}\n"
_PUSH_ONLY = "on:\n  push:\n    branches: [main]\njobs: {}\n"
_STEP = {
    "step": 1,
    "phase": "pre-deploy",
    "hermetic": True,
    "action": "a",
    "command": "true",
    "expected": "e",
    "fix_if": "f",
}
_AFTER = {**_STEP, "step": 2, "phase": "post-deploy", "after_merge": True, "after_merge_reason": "runs only after merge"}


def _plan(slug: str, scope: list[dict], **extra: object) -> dict:
    return {
        "schema_version": 2,
        "slug": slug,
        "intent": "fixture",
        "plan_type": "IMPLEMENTATION",
        "verification_tier": "V2",
        "plan_path": f"docs/plans/PLAN-{slug}.yaml",
        "phase": "fixture",
        "scope": scope,
        "acceptance_criteria": ["a"],
        "verification_plan": [_STEP, _AFTER],
        "execution_steps": ["s"],
        **extra,
    }


def _ledger(**over: object) -> dict:
    base = {
        "pipeline": True,
        "outcomes": [{"outcome": "sent", "ends": "delivered"}],
        "denominator": "outside count",
        "reconcile_step": 2,
    }
    base.update(over)
    return base


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "contracts").mkdir(parents=True)
    shutil.copy(_REPO / "docs" / "contracts" / "item-outcomes.yaml", tmp_path / "docs" / "contracts" / "item-outcomes.yaml")
    (tmp_path / "docs" / "plans").mkdir()
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    return tmp_path


def _write_plan(tree: Path, slug: str, scope: list[dict], **extra: object) -> str:
    name = f"PLAN-{slug}.yaml"
    (tree / "docs" / "plans" / name).write_text(yaml.dump(_plan(slug, scope, **extra)), encoding="utf-8")
    return name


def _workflow(tree: Path, name: str, text: str) -> None:
    (tree / ".github" / "workflows" / name).write_text(text, encoding="utf-8")


def _run(tree: Path, added: set[str]) -> list[str]:
    failed: list[str] = []
    validate_plan_item_outcomes(failed, plans_dir=tree / "docs" / "plans", added_plan_names=added, root=tree)
    return failed


def _row(file: str, action: str = "Modify", purpose: str = "edit") -> dict:
    return {"file": file, "action": action, "purpose": purpose}


def test_persona_telemetry_send_plan_fails(tree: Path) -> None:
    live = _REPO / "docs" / "plans" / "PLAN-persona-telemetry-send.yaml"
    data = yaml.safe_load(live.read_text(encoding="utf-8"))
    assert "item_outcomes" not in data
    assert data["scope"][0]["file"] == ".github/workflows/persona-telemetry-send.yml"
    shutil.copy(live, tree / "docs" / "plans" / live.name)
    failed = _run(tree, {live.name})
    assert any("persona-telemetry-send.yml" in f and "leg a" in f for f in failed), failed


def test_modified_scheduled_workflow_triggers(tree: Path) -> None:
    for text in (
        _SCHEDULED,
        "on: schedule\njobs: {}\n",
        "on: [push, schedule]\njobs: {}\n",
        "on:\n  workflow_run:\n    workflows: [CI]\njobs: {}\n",
    ):
        _workflow(tree, "w.yml", text)
        name = _write_plan(tree, "p", [_row(".github/workflows/w.yml")])
        assert any("leg b" in f for f in _run(tree, {name})), text
    _workflow(tree, "w.yml", "on:\n  workflow_dispatch:\njobs: {}\n")
    assert _run(tree, {name}) == []


def test_modify_adding_schedule_triggers(tree: Path) -> None:
    _workflow(tree, "w.yml", "on:\n  workflow_dispatch:\njobs: {}\n")
    name = _write_plan(tree, "p", [_row(".github/workflows/w.yml", purpose="add a cron every hour")])
    assert any("leg b" in f for f in _run(tree, {name}))


def test_delete_scheduled_workflow_triggers(tree: Path) -> None:
    _workflow(tree, "w.yml", _SCHEDULED)
    name = _write_plan(tree, "p", [_row(".github/workflows/w.yml", "Delete", "remove")])
    assert any("leg b" in f for f in _run(tree, {name}))


def test_leg_b_bad_inputs_fail(tree: Path) -> None:
    cases = {
        "absent.yml": None,
        "empty.yml": "",
        "list.yml": "- a\n- b\n",
        "noon.yml": "jobs: {}\n",
        "null.yml": "on:\njobs: {}\n",
        "int.yml": "on: 5\njobs: {}\n",
        "bad.yml": "on: [unclosed\n",
    }
    for file, text in cases.items():
        if text is not None:
            _workflow(tree, file, text)
        name = _write_plan(tree, "p", [_row(f".github/workflows/{file}")])
        failed = _run(tree, {name})
        assert any(file in f for f in failed), (file, failed)


def test_check_registered() -> None:
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_plan_item_outcomes")
    assert entry.pre is True


def test_ledger_satisfies(tree: Path) -> None:
    _workflow(tree, "w.yml", _SCHEDULED)
    scope = [_row(".github/workflows/w.yml")]
    name = _write_plan(tree, "p", scope)
    assert _run(tree, {name})
    name = _write_plan(tree, "p", scope, item_outcomes=_ledger())
    assert _run(tree, {name}) == []
    name = _write_plan(tree, "p", scope, item_outcomes={"pipeline": False, "not_pipeline_reason": "only edits a comment line"})
    assert _run(tree, {name}) == []


def test_ledger_skips_legs(tree: Path) -> None:
    name = _write_plan(tree, "p", [_row(".github/workflows/absent.yml")], item_outcomes=_ledger())
    assert _run(tree, {name}) == []


def test_contract_bad_pattern_fails(tree: Path) -> None:
    path = tree / "docs" / "contracts" / "item-outcomes.yaml"
    good = yaml.safe_load(path.read_text(encoding="utf-8"))
    _workflow(tree, "w.yml", _SCHEDULED)
    name = _write_plan(tree, "p", [_row(".github/workflows/w.yml")])
    for key, value in (("purpose_pattern", None), ("purpose_pattern", 5), ("workflow_file_pattern", "(unclosed")):
        bad = yaml.safe_load(yaml.safe_dump(good))
        if value is None:
            del bad["trigger"][key]
        else:
            bad["trigger"][key] = value
        path.write_text(yaml.safe_dump(bad), encoding="utf-8")
        failed = _run(tree, {name})
        assert any(key in f for f in failed), (key, failed)
    path.write_text("{ unreadable", encoding="utf-8")
    assert any("unreadable" in f for f in _run(tree, {name}))


def test_reconcile_step_must_be_after_merge(tree: Path) -> None:
    name = _write_plan(tree, "p", [_row("scripts/x.py")], item_outcomes=_ledger(reconcile_step=1))
    assert any("not an after_merge step" in f for f in _run(tree, set()))
    name = _write_plan(tree, "p", [_row("scripts/x.py")], item_outcomes=_ledger(reconcile_step=9))
    assert any("names no verification_plan step" in f for f in _run(tree, set()))
    bound = {"kind": "count", "limit": "0", "failing_step": 7}
    name = _write_plan(
        tree,
        "p",
        [_row("scripts/x.py")],
        item_outcomes=_ledger(outcomes=[{"outcome": "d", "ends": "named_loss", "bound": bound}]),
    )
    assert any("failing_step 7" in f for f in _run(tree, set()))
    name = _write_plan(tree, "p", [_row("scripts/x.py")], item_outcomes=_ledger())
    assert _run(tree, {name}) == []


def test_unreadable_workflow_fails(tree: Path) -> None:
    _workflow(tree, "w.yml", "on: [unclosed\n")
    name = _write_plan(tree, "p", [_row(".github/workflows/w.yml")])
    assert any("w.yml" in f for f in _run(tree, {name}))


def test_existing_plans_not_bound(tree: Path) -> None:
    _workflow(tree, "w.yml", _SCHEDULED)
    _write_plan(tree, "p", [_row(".github/workflows/w.yml", "Create", "a scheduled cron")])
    assert _run(tree, set()) == []


def test_non_file_workflow_row_triggers(tree: Path) -> None:
    for file in (".github/workflows", ".github/workflows/", ".github/workflows/*.yml", ".github/workflows/sub/x.yml"):
        for action in ("Create", "Modify", "Delete"):
            name = _write_plan(tree, "p", [_row(file, action)])
            assert any("leg c" in f for f in _run(tree, {name})), (file, action)
    name = _write_plan(tree, "p", [_row("./.github\\workflows\\x.yml", "Create", "a schedule")])
    assert any("leg a" in f for f in _run(tree, {name}))


def test_push_only_workflow_not_bound(tree: Path) -> None:
    _workflow(tree, "w.yml", _PUSH_ONLY)
    name = _write_plan(tree, "p", [_row(".github/workflows/w.yml")])
    assert _run(tree, {name}) == []


def test_unresolved_base_skips(tree: Path) -> None:
    with (
        patch.object(module._common, "status_diff_base", return_value=None),
        patch.object(module.registry, "skipped") as skipped,
        patch.object(module.registry, "examined") as examined,
    ):
        failed: list[str] = []
        validate_plan_item_outcomes(failed, plans_dir=tree / "docs" / "plans", root=tree)
    assert failed == []
    skipped.assert_called_once()
    examined.assert_not_called()


def test_live_corpus_passes(capsys: pytest.CaptureFixture[str]) -> None:
    failed: list[str] = []
    validate_plan_item_outcomes(failed, added_plan_names=set(), root=_REPO)
    assert failed == []
    from scripts.roadmap.plan_document import load

    hits = {"leg a": 0, "leg b": 0, "leg c": 0}
    scanned = 0
    for path in sorted((_REPO / "docs" / "plans").glob("PLAN-*.yaml")):
        try:
            doc = load(path)
        except Exception:  # noqa: BLE001
            continue
        if doc.plan_type != "IMPLEMENTATION" or doc.schema_version < 7:
            continue
        scanned += 1
        reason = plan_needs_ledger(doc, _REPO)
        if reason:
            hits[reason[:5]] = hits.get(reason[:5], 0) + 1
    with capsys.disabled():
        print(f"item-outcomes live corpus (v7 IMPLEMENTATION only, {scanned} plans): {hits}")


def test_plan_needs_ledger_pure() -> None:
    doc = SimpleNamespace(scope=[SimpleNamespace(file="scripts/x.py", action="Modify", purpose="a schedule")])
    assert plan_needs_ledger(doc, _REPO) is None


def test_plan_needs_ledger_reports_a_bad_contract(tree: Path) -> None:
    (tree / "docs" / "contracts" / "item-outcomes.yaml").write_text("{ unreadable", encoding="utf-8")
    doc = SimpleNamespace(scope=[SimpleNamespace(file="scripts/x.py", action="Modify", purpose="x")])
    assert "unreadable" in (plan_needs_ledger(doc, tree, plans_dir=tree / "docs" / "plans") or "")


def test_unparseable_plan_is_left_to_plan_documents(tree: Path) -> None:
    (tree / "docs" / "plans" / "PLAN-broken.yaml").write_text("slug: [unclosed\n", encoding="utf-8")
    assert _run(tree, {"PLAN-broken.yaml"}) == []


def test_added_names_come_from_the_status_diff(tree: Path) -> None:
    name = _write_plan(tree, "p", [_row(".github/workflows/absent.yml")])
    diff = [("A", f"docs/plans/{name}"), ("M", "docs/plans/PLAN-other.yaml"), ("A", "scripts/x.py")]
    with (
        patch.object(module._common, "status_diff_base", return_value="abc"),
        patch.object(module._common, "get_status_aware_diff", return_value=diff),
    ):
        failed: list[str] = []
        validate_plan_item_outcomes(failed, plans_dir=tree / "docs" / "plans", root=tree)
    assert any("leg b" in f for f in failed)


def test_contract_bucket_is_pinned() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "scripts.checks.contracts.release_table", "--path", "docs/contracts/item-outcomes.yaml"],
        capture_output=True,
        text=True,
        cwd=_REPO,
        check=True,
    ).stdout
    assert out == "docs/contracts/item-outcomes.yaml release_schema_defaults\n"


def test_the_default_contract_is_the_releases_in_a_project_that_holds_none(tmp_path: Path) -> None:
    here = module._load_patterns(None)
    assert not isinstance(here, str)
    with use_project(make_fixture_project(tmp_path)):
        assert module._load_patterns(None) == here
        assert "unreadable" in str(module._load_patterns(tmp_path / "docs" / "plans"))
