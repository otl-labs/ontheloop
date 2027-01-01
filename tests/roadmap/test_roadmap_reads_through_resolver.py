"""The plan tooling in scripts/roadmap reads through the path resolver (rec-5948, PLAN-roadmap-plan-tooling-resolver)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.paths import CONTRACTS_REL, ENV_VAR, contract_rel, role_rel
from scripts.roadmap import (
    plan_decision_drafts,
    plan_fingerprint,
    plan_wording_check,
    roadmap_archive,
    scope_projection,
)
from scripts.roadmap.find_plan import find_plan_file
from tests.fixtures.project_root import fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
MODULES = (
    "scripts/roadmap/find_plan.py",
    "scripts/roadmap/plan_audit.py",
    "scripts/roadmap/plan_document.py",
    "scripts/roadmap/plan_edges.py",
    "scripts/roadmap/plan_fingerprint.py",
    "scripts/roadmap/plan_fork_lines.py",
    "scripts/roadmap/plan_lint/__init__.py",
    "scripts/roadmap/plan_lint/companions.py",
    "scripts/roadmap/plan_lint/headroom.py",
    "scripts/roadmap/plan_obligations.py",
    "scripts/roadmap/plan_decision_drafts.py",
    "scripts/roadmap/scope_projection.py",
    "scripts/roadmap/read_set_report.py",
    "scripts/roadmap/vp_evidence.py",
    "scripts/roadmap/approval_routing.py",
)


def test_find_plan_uses_project_root(fixture_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    plan = fixture_project / "docs" / "plans" / "PLAN-x.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text("slug: x\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert find_plan_file("docs/plans/PLAN-x.yaml") == plan


def test_the_wording_check_pins_the_project_root_to_the_tree_it_runs_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_VAR, "/another/tree")
    assert plan_wording_check.default_runner(["printenv", ENV_VAR], tmp_path, 30).stdout.strip() == str(tmp_path)


def test_plan_tooling_holds_zero_sites() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    for module in MODULES:
        text = (REPO / module).read_text(encoding="utf-8")
        sites = _repo_paths.path_sites(text, index, table) or []
        assert [(s.line, s.literal) for s in _repo_paths._gated(module, sites, rows)] == [], module
        assert root_sites(text)[0] == [], module


def test_plan_audit_logs_follow_project_root(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts.roadmap import plan_audit

    log = fixture_project / "logs" / ".recommendations-log.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"id": "rec-1", "status": "closed", "execution_result": "compound"}), encoding="utf-8")
    with pytest.raises(SystemExit):
        plan_audit.audit_pr_urls()
    assert "SAFE: 1" in capsys.readouterr().out
    plan = fixture_project / "docs" / "plans" / "PLAN-p.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text(yaml.safe_dump({"scope": []}), encoding="utf-8")
    for child in (fixture_project / "logs").iterdir():
        child.unlink()
    (fixture_project / "logs").rmdir()
    monkeypatch.setattr(plan_audit, "find_plan_file", lambda: plan)
    done = type("D", (), {"returncode": 0, "stdout": "agent/p\n"})()
    with (
        patch("scripts.roadmap.plan_audit.subprocess.run", return_value=done),
        patch.object(sys, "argv", ["plan_audit"]),
        pytest.raises(SystemExit),
    ):
        plan_audit.main()
    written = fixture_project / "ontheloop" / ".local" / "logs" / ".plan-audit-log.jsonl"
    assert json.loads(written.read_text(encoding="utf-8"))["branch"] == "agent/p"
    assert not (fixture_project / "logs").exists()


def test_find_plan_runs_as_module() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "scripts.roadmap.find_plan"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip()


def test_fingerprint_names_are_byte_identical() -> None:
    assert plan_fingerprint.tree_files() == (
        "docs/DECISIONS.md",
        "docs/DECISIONS_ARCHIVE.md",
        "docs/ROADMAP-PLATFORM.yaml",
        "docs/ROADMAP-PLATFORM-ARCHIVE.yaml",
        "docs/contracts/north-star.yaml",
    )
    assert plan_fingerprint.hashed_block_files() == frozenset(
        {"docs/DECISIONS.md", "docs/ROADMAP-PLATFORM.yaml", "docs/contracts/north-star.yaml"}
    )
    assert roadmap_archive.archive_path_for(Path(role_rel("roadmap"))).as_posix() == role_rel("roadmap_archive")
    assert plan_fingerprint.sidecar_rel("x") == "docs/plans/approved/x.yaml"
    assert CONTRACTS_REL == "docs/contracts"
    assert contract_rel("north-star.yaml") == "docs/contracts/north-star.yaml"


def test_draft_rules_read_from_active_project(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    (data_root / "docs" / "contracts").mkdir(parents=True)
    live = (REPO / "docs" / "contracts" / "decision-kind.yaml").read_text(encoding="utf-8")
    (data_root / "docs" / "contracts" / "decision-kind.yaml").write_text("values: [bogus]\n", encoding="utf-8")
    assert "bogus" not in live
    with patch.object(plan_decision_drafts, "_read_yaml", wraps=plan_decision_drafts._read_yaml) as read:
        plan_decision_drafts.findings_for_plan(data_root / "absent-plan.yaml", data_root)
    assert all(not str(call.args[0]).startswith(str(data_root)) for call in read.call_args_list)
    assert plan_decision_drafts._read_yaml("decision-kind.yaml").get("values") != ["bogus"]


def test_scope_projection_reads_project_roadmap(fixture_project: Path) -> None:  # noqa: F811
    seen: list[Path] = []

    def _load(path: Path) -> object:
        seen.append(Path(path))
        return type("Doc", (), {"tier_items": []})()

    with patch.object(scope_projection.platform_roadmap, "load", _load):
        assert scope_projection.project(["scripts/only_here.py"]) == []
    assert seen == [fixture_project / role_rel("roadmap")]
