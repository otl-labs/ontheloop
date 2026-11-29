"""TestBuildReport, moved unchanged out of tests/test_plan_obligations.py (PLAN-plan-lint relief)."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.roadmap import plan_obligations


def _base_scope() -> dict:
    return {
        "schema_version": 4,
        "plan_type": "IMPLEMENTATION",
        "slug": "fixture-probe",
        "plan_path": "docs/plans/PLAN-fixture-probe.yaml",
        "scope": [
            {"file": "scripts/checks/roadmap/validate_x.py", "action": "Create", "purpose": "p"},
            {"file": "scripts/checks/roadmap/_manifest.py", "action": "Modify", "purpose": "p"},
            {"file": "config/ci_rca_taxonomy.yaml", "action": "Modify", "purpose": "p"},
            {"file": "tests/checks/roadmap/test_validate_x.py", "action": "Create", "purpose": "p"},
        ],
    }


def _write(tmp_path: Path, data: dict, name: str = "PLAN-fixture-probe.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


class TestBuildReport:
    def test_complete_plan_reports_no_findings(self, tmp_path: Path) -> None:
        path = _write(tmp_path, _base_scope())
        report = plan_obligations.build_report(path)
        assert "no unmet registration obligations" in report

    def test_incomplete_plan_reports_each_finding(self, tmp_path: Path) -> None:
        data = _base_scope()
        data["scope"] = [r for r in data["scope"] if r["file"] != "config/ci_rca_taxonomy.yaml"]
        path = _write(tmp_path, data)
        report = plan_obligations.build_report(path)
        assert "config/ci_rca_taxonomy.yaml" in report


_DRAFT = (
    "## Decision {{N}}: Drafted\n\n```yaml\nnumber: {{N}}\nsignificance:\n  value: numbered_decision\n  justification: r.\n"
    "kind:\n  value: direction\n  justification: j.\n```\n\n**Status:** Decided\n\n"
    "**Options considered:** a second table -- rejected: it would drift.\n"
)


def _head_root(tmp_path: Path, data: dict, sidecar: bool) -> Path:
    head = tmp_path / "head"
    (head / "docs" / "plans" / "approved").mkdir(parents=True)
    if sidecar:
        blocks = [{"id": "b", "file": "docs/DECISIONS.md", "before": "", "after": _DRAFT}]
        side = {"schema_version": 1, "slug": data["slug"], "blocks": blocks}
        (head / "docs" / "plans" / "approved" / f"{data['slug']}.yaml").write_text(yaml.safe_dump(side), encoding="utf-8")
    return head


def test_data_root_reads_head_sidecar_drafts(tmp_path: Path) -> None:
    data = _base_scope()
    plan = _write(tmp_path, data)
    head = _head_root(tmp_path, data, sidecar=True)
    without = plan_obligations.build_report(plan)
    with_root = plan_obligations.build_report(plan, data_root=head)
    assert "decision_drafts: none" in without
    assert "decision_drafts: 1 drafted" in with_root
    assert "no unmet registration obligations" in with_root


def test_default_data_root_is_unchanged(tmp_path: Path) -> None:
    plan = _write(tmp_path, _base_scope())
    assert plan_obligations.build_report(plan, data_root=None) == plan_obligations.build_report(plan)
    assert plan_obligations.evaluate_plan(plan, data_root=None) == plan_obligations.evaluate_plan(plan)


def test_data_root_never_runs_head_code(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    import sys

    data = _base_scope()
    data["bundled_recommendations"] = ["rec-1"]
    plan = _write(tmp_path, data)
    head = _head_root(tmp_path, data, sidecar=False)
    marker = tmp_path / "marker"
    for rel in ("scripts/roadmap/plan_lint/acceptance.py", "scripts/checks/__init__.py"):
        target = head / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"open({str(marker)!r}, 'w').write('ran')\n", encoding="utf-8")
    calls: list[object] = []
    real_run = subprocess.run

    def spy(*args: object, **kwargs: object) -> object:
        calls.append(kwargs.get("cwd"))
        return real_run(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", spy)
    before = set(sys.modules)
    report = plan_obligations.build_report(plan, data_root=head)
    assert not marker.exists()
    assert str(head) not in {str(c) for c in calls}
    assert "acceptance_decidable: not evaluated (data-only root)" in report
    lines = report.splitlines()
    first = next(i for i, line in enumerate(lines) if "not evaluated (data-only root)" in line)
    assert all("not evaluated" in line for line in lines[first : first + 3])
    assert "networkx" not in (set(sys.modules) - before)
