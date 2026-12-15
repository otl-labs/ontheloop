from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.roadmap import _plan_sidecar_approval
from scripts.checks.roadmap import validate_plan_documents as module
from scripts.checks.roadmap.validate_plan_documents import validate_plan_documents

_SLUG = "render-fixture"
_TLDR_OVER = "x" * 601


@pytest.fixture(autouse=True)
def _stubbed_lookups(monkeypatch):
    from scripts.roadmap import approved_text_provenance as prov

    approved = prov.Verdict(prov.APPROVED, "run 1 approver operator-fixture")
    monkeypatch.setattr(
        _plan_sidecar_approval, "sidecar_provenance", lambda slug, root, in_push, deadline: (approved, "enforce", None)
    )
    monkeypatch.setattr(module._plan_rescout_wiring, "run", lambda **_: ([], [], " re-scout barrier: stubbed"))


def _write_sidecar(root: Path, tldr: str | None) -> None:
    data: dict = {
        "schema_version": 1,
        "slug": _SLUG,
        "blocks": [{"id": "b", "file": "docs/x.md", "before": "a", "after": "a b"}],
    }
    if tldr is not None:
        data["tldr"] = tldr
    target = root / "docs" / "plans" / "approved" / f"{_SLUG}.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _plan_file(plans: Path) -> None:
    data = {
        "schema_version": 5,
        "handoff_policy": {"full_validation_required_before_commit": True, "timeout_disposition": "blocked"},
        "slug": _SLUG,
        "intent": "Exercise the render-refusal leg.",
        "plan_type": "IMPLEMENTATION",
        "verification_tier": "V2",
        "plan_path": f"docs/plans/PLAN-{_SLUG}.yaml",
        "phase": "test",
        "scope": [{"file": "tests/test_example.py", "action": "Create", "purpose": "Add coverage."}],
        "acceptance_criteria": ["Covered."],
        "verification_plan": [
            {
                "step": 1,
                "phase": "pre-deploy",
                "action": "test",
                "command": "pytest tests/test_example.py",
                "expected": "passes",
                "fix_if": "repair",
            }
        ],
        "execution_steps": ["Implement."],
    }
    (plans / f"PLAN-{_SLUG}.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _run(plans: Path, slugs: set[str]) -> list[str]:
    failed: list[str] = []
    validate_plan_documents(failed, plans_dir=plans, added_plan_names=set(), changed_sidecar_slugs=slugs)
    return failed


@pytest.mark.parametrize("event", ["pull_request", None], ids=["pull_request", "unset"])
def test_changed_sidecar_over_render_cap_fails_everywhere(tmp_path, capsys, monkeypatch, event) -> None:
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: None)
    if event:
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    else:
        monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    plans = tmp_path / "plans"
    plans.mkdir()
    _plan_file(plans)
    _write_sidecar(tmp_path, _TLDR_OVER)
    failed = _run(plans, {_SLUG})
    assert failed == ["Plan document schema validation"]
    assert "the approval run would refuse to render this sidecar: tldr is over 600 characters" in capsys.readouterr().out


def test_unchanged_sidecar_is_not_read(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: None)
    plans = tmp_path / "plans"
    plans.mkdir()
    _plan_file(plans)
    _write_sidecar(tmp_path, None)
    assert _run(plans, set()) == []
    assert "refuse to render" not in capsys.readouterr().out


def test_refusals_branches(tmp_path) -> None:
    from scripts.checks.roadmap import _plan_render_refusal as leg

    assert leg.refusals("PLAN-x.yaml", _SLUG, tmp_path) == []
    _write_sidecar(tmp_path, "fine")
    assert leg.refusals("PLAN-x.yaml", _SLUG, tmp_path) == []
    target = tmp_path / "docs" / "plans" / "approved" / f"{_SLUG}.yaml"
    target.write_text("schema_version: [1\n", encoding="utf-8")
    assert leg.refusals("PLAN-x.yaml", _SLUG, tmp_path) == []
    target.write_bytes(b"\xff\xfe\x00bad")
    assert leg.refusals("PLAN-x.yaml", _SLUG, tmp_path) == []
    _write_sidecar(tmp_path, _TLDR_OVER)
    messages = leg.refusals("PLAN-x.yaml", _SLUG, tmp_path)
    assert len(messages) == 1 and "tldr is over 600 characters" in messages[0] and f"{_SLUG}.yaml" in messages[0]


def test_run_filters_on_version_and_slug(tmp_path) -> None:
    from scripts.checks.roadmap import _plan_render_refusal as leg

    _write_sidecar(tmp_path, _TLDR_OVER)
    path = Path("PLAN-x.yaml")
    old = SimpleNamespace(schema_version=4, slug=_SLUG)
    new = SimpleNamespace(schema_version=5, slug=_SLUG)
    assert leg.run(path, old, tmp_path, {_SLUG}) == []
    assert leg.run(path, new, tmp_path, set()) == []
    assert len(leg.run(path, new, tmp_path, {_SLUG})) == 1
