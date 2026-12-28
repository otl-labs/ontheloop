"""Acceptance tests for the config-role-reads leg of validate_file_location_roots (rec-6110, T4.40 c42)."""

from __future__ import annotations

import importlib
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts import release_table
from scripts.paths import release_root, role, role_rel, role_table
from scripts.settings.current_homes import load_current_homes

leg = importlib.import_module("scripts.checks.hygiene._config_role_reads")
host = importlib.import_module("scripts.checks.hygiene.validate_file_location_roots")
_REPO = Path(__file__).resolve().parents[3]
ROLES_PATH = "docs/contracts/path-roles.yaml"
CLS_PATH = "docs/contracts/release-classification.yaml"
CLS = """directories:
  scripts/: repository_only
  src/: repository_only
  docs/: repository_only
  config/: repository_only
  ontheloop/: repository_only
files: {}
"""
ROOTS = "roots: {project: project_root, instance: instance_root, runtime: runtime_root, release: release_root}\n"
ROWS = {
    "cap": "{root: project, path: config/cap.yaml, required: true}",
    "dq": "{root: project, path: config/dq/, required: true}",
    "dq_ops": "{root: project, path: config/dq/ops.yaml, required: true}",
    "readme": "{root: project, path: docs/a.md, required: true}",
}
TRACKED: dict[str, str | None] = {
    "docs/a.md": "x\n",
    "config/cap.yaml": "x: 1\n",
    "config/plain.yaml": "x: 1\n",
    "config/dq/ops.yaml": "x: 1\n",
    "config/dq/other.yaml": "x: 1\n",
    "scripts/__init__.py": "",
    "src/__init__.py": "",
    CLS_PATH: CLS,
}


def roles_text(rows: dict[str, str] | None = None) -> str:
    body = rows if rows is not None else ROWS
    lines = "".join(f"  {name}: {row}\n" for name, row in sorted(body.items()))
    return ROOTS + ("roles:\n" + lines if lines else "roles: {}\n")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _write(root: Path, files: Mapping[str, str | None]) -> None:
    for rel, text in files.items():
        target = root / rel
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _commit(root: Path, msg: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", msg)


def make_repo(tmp_path: Path, base: Mapping[str, str | None], branch: Mapping[str, str | None], roles: bool = True) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(root, "config", key, value)
    start = {**TRACKED, **({ROLES_PATH: roles_text()} if roles else {})}
    _write(root, {**start, **base})
    _commit(root, "base")
    bare = root.parent / "origin.git"
    _git(root.parent, "init", "-q", "--bare", str(bare))
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "push", "-q", "origin", "main")
    _git(root, "fetch", "-q", "origin")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, branch)
    _commit(root, "branch")
    return root


def run_leg(root: Path) -> list[str]:
    failed: list[str] = []
    leg.check_config_role_reads(root, "origin/main", failed)
    return failed


def mine(failed: list[str]) -> list[str]:
    return [f for f in failed if f.startswith("config role reads:")]


@pytest.fixture(autouse=True)
def _no_push_context(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)


def test_new_literal_of_roled_file_fails(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"scripts/m.py": "X = 1\n"}, {"scripts/m.py": 'X = "config/cap.yaml"\n'})
    found = mine(run_leg(root))
    assert len(found) == 1 and "scripts/m.py" in found[0] and "config/cap.yaml" in found[0]
    assert "rose" not in found[0]


def test_kept_or_removed_literal_passes(tmp_path: Path) -> None:
    base = {"scripts/m.py": 'X = "config/cap.yaml"\n', "scripts/n.py": 'Y = "config/dq/ops.yaml"\n'}
    root = make_repo(tmp_path, base, {"scripts/m.py": 'X = "config/cap.yaml"\nZ = 2\n', "scripts/n.py": "Y = 1\n"})
    assert mine(run_leg(root)) == []


def test_new_module_literal_fails(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {}, {"scripts/new.py": 'X = "config/dq/ops.yaml"\n'})
    failed: list[str] = []
    host.registry.pop_declaration()
    host.validate_file_location_roots(failed, root=root)
    assert any("scripts/new.py" in f for f in mine(failed))


def test_manifest_glob_and_lambda_sites_do_not_count(tmp_path: Path) -> None:
    branch = {
        "scripts/m.py": 'E = Entry(pre_globs=["config/cap.yaml"])\nG = "config/*.yaml"\nP = "config/plain.yaml"\n',
        "src/handler.py": 'X = "config/cap.yaml"\n',
    }
    root = make_repo(tmp_path, {}, branch)
    assert mine(run_leg(root)) == []


def test_role_added_in_diff_counts_both_sides(tmp_path: Path) -> None:
    rows = {**ROWS, "plain": "{root: project, path: config/plain.yaml, required: true}"}
    base = {"scripts/m.py": 'X = "config/plain.yaml"\n'}
    root = make_repo(tmp_path, base, {ROLES_PATH: roles_text(rows), "scripts/m.py": 'X = "config/plain.yaml"\nY = 1\n'})
    assert mine(run_leg(root)) == []


def instance_files() -> dict[str, str | None]:
    return {
        "docs/contracts/project-configuration.yaml": (
            "files: {project_file: ontheloop/project.yaml, local_root: ontheloop/.local/}\n"
        ),
        "ontheloop/project.yaml": "schema_version: 1\n",
    }


def test_role_moved_off_config_keeps_counting(tmp_path: Path) -> None:
    rows = {**ROWS, "cap": "{root: instance, path: cap.yaml, required: true}"}
    branch = {
        ROLES_PATH: roles_text(rows),
        "config/cap.yaml": None,
        "ontheloop/cap.yaml": "x: 1\n",
        "scripts/m.py": 'X = "ontheloop/cap.yaml"\n',
    }
    root = make_repo(tmp_path, {**instance_files(), "scripts/m.py": "X = 1\n"}, branch)
    found = mine(run_leg(root))
    assert len(found) == 1 and "ontheloop/cap.yaml" in found[0]


@pytest.mark.parametrize(
    "spelling",
    [
        'role("dq") / "ops.yaml"',
        'ROOT / role_rel("dq") / "ops.yaml"',
        'paths.role("dq") / "ops.yaml"',
        'role("dq").joinpath("ops.yaml")',
        'os.path.join(role_rel("dq"), "ops.yaml")',
        'Path(role_rel("dq"), "ops.yaml")',
    ],
)
def test_folder_role_join_to_own_role_counts(tmp_path: Path, spelling: str) -> None:
    other = 'O = role("dq") / "other.yaml"\n'
    root = make_repo(tmp_path, {"scripts/m.py": other}, {"scripts/m.py": f"{other}X = {spelling}\n"})
    found = mine(run_leg(root))
    assert len(found) == 1 and "config/dq/ops.yaml" in found[0]


REPLACED = {
    "agents": "config/agents.yaml",
    "arrival": "config/telemetry/arrival.yaml",
    "arrival_declarations": "ontheloop/warehouse/arrival_declarations.yaml",
    "capture": "config/telemetry/capture.yaml",
    "ci_rca_coverage": "ontheloop/ci_rca/coverage.yaml",
    "ci_rca_taxonomy_instance": "ontheloop/ci_rca/taxonomy.yaml",
    "composite_action_body_baseline": "config/composite_action_body_baseline.yaml",
    "config_personal": "config/config.personal.yaml",
    "cost_reconciliation": "config/agent/cost_reconciliation.yaml",
    "current_homes": "ontheloop/settings/current_homes.yaml",
    "coverage_baseline": "config/coverage_baseline.yaml",
    "data_quality": "config/agent/data_quality/",
    "data_quality_ops": "config/agent/data_quality/ops.yaml",
    "decision_census": "config/agent/decision_census.yaml",
    "decision_supersession_waivers": "config/decision_supersession_waivers.yaml",
    "dq_tombstones": "config/agent/data_quality/dq_tombstones.yaml",
    "ducklake_version": "config/lambda/ducklake/version.yaml",
    "feature_flags": "config/feature_flags.yaml",
    "fidelity_baseline": "config/agent/data_quality/decisions/fidelity_baseline.yaml",
    "glossary_read_as": "ontheloop/glossary/read_as.yaml",
    "mypy_baseline": "config/mypy_baseline.yaml",
    "ops_decisions": "config/agent/data_quality/decisions/ops_decisions.yaml",
    "ops_execution_plans": "config/agent/data_quality/decisions/ops_execution_plans.yaml",
    "ops_recommendations": "config/agent/data_quality/decisions/ops_recommendations.yaml",
    "orphan_baseline": "config/agent/data_quality/decisions/orphan_baseline.yaml",
    "parser_versions": "config/session_capture/parser_versions.yaml",
    "persona_image": "config/persona_image.yaml",
    "persona_verdict_egress": "config/persona_verdict_egress.yaml",
    "read_sets": "ontheloop/roadmap/read_sets.yaml",
    "roadmap_liveness_baseline": "config/roadmap_liveness_baseline.yaml",
    "schedules": "config/lambda/scheduled_workflow_dispatcher/schedules.yaml",
    "source_registry_instance": "ontheloop/agents/source_registry.yaml",
    "status_sources": "ontheloop/telemetry/status_sources.yaml",
    "structural_size_budgets": "config/structural_size_budgets.yaml",
}


def test_roles_resolve_to_replaced_literals() -> None:
    assert {name: role_rel(name) for name in REPLACED} == REPLACED
    detectors = role("sensitive_value_detectors").relative_to(release_root()).as_posix()
    assert detectors == "config/sensitive_value_detectors.yaml"
    assert role_table()["sensitive_value_detectors"].root == "release"
    taxonomy = role("ci_rca_taxonomy").relative_to(release_root()).as_posix()
    assert taxonomy == "config/ci_rca/taxonomy.yaml"
    assert role_table()["ci_rca_taxonomy"].root == "release"
    registry = role("source_registry").relative_to(release_root()).as_posix()
    assert registry == "config/agents/source_registry.yaml"
    assert role_table()["source_registry"].root == "release"


def test_current_homes_name_roles() -> None:
    body = yaml.safe_load((_REPO / "docs/contracts/project-configuration.yaml").read_text(encoding="utf-8"))
    settings = body["files"]["project_file"]
    instance = settings.rsplit("/", 1)[0] + "/"
    clone = body["files"]["local_root"].rstrip("/") + "/config.yaml"
    held = {str(e["current_home"]) for e in load_current_homes().values() if e and e["current_home"]}
    homes = sorted(h for h in held - {settings, clone} if h.startswith(("config/", instance)))
    rels = {role_rel(r.name).rstrip("/") for r in role_table().values() if r.root in ("project", "instance")}
    assert homes and [h for h in homes if h.rstrip("/") not in rels] == []


CONVERTED = (
    "scripts/checks/ci_guards/validate_claude_p_retry_wrapper.py",
    "scripts/checks/ci_guards/validate_project_region.py",
    "scripts/checks/contracts/validate_actions_capacity.py",
    "scripts/checks/contracts/validate_arrival_expectations.py",
    "scripts/checks/contracts/validate_composite_action_shape_rosters.py",
    "scripts/checks/decisions/append_only_census.py",
    "scripts/checks/decisions/append_only_census_recs.py",
    "scripts/checks/decisions/consolidation_inventory/_structured.py",
    "scripts/checks/decisions/standards_census.py",
    "scripts/checks/hygiene/derived_list_rank.py",
    "scripts/checks/hygiene/validate_status_line_emitters.py",
    "scripts/checks/misc/_persona_verdict_container.py",
    "scripts/checks/misc/validate_capture_coverage.py",
    "scripts/checks/misc/validate_persona_verdict_egress.py",
    "scripts/checks/misc/validate_schedule_register.py",
    "scripts/checks/ops_governance/check_source_registry.py",
    "scripts/checks/roadmap/validate_roadmap_liveness.py",
    "scripts/ci_rca/coverage.py",
    "scripts/ci_rca/evidence/__init__.py",
    "scripts/ci_rca/taxonomy.py",
    "scripts/cost_reconciliation.py",
    "scripts/import_governance.py",
    "scripts/smoke_test_inference_credentials.py",
    "scripts/ops_portal/decisions.py",
    "scripts/ops_portal/rec_write_guidance.py",
    "scripts/telemetry_fact_index/sources.py",
    "scripts/telemetry_verify/session_presence.py",
)


def test_converted_modules_hold_no_roled_literal() -> None:
    loaded = leg._load(_REPO, None)
    assert isinstance(loaded, leg.Loaded)
    held = {m: leg.module_sites((_REPO / m).read_text(encoding="utf-8"), loaded.head, loaded.roles) for m in CONVERTED}
    assert {m: s for m, s in held.items() if s} == {}


def test_lambda_bundle_defaults_equal_roles() -> None:
    from src.common import ducklake_version
    from src.data.handlers import workflow_dispatcher_handler

    version = ducklake_version._DEFAULT_VERSION_CONFIG_PATH.resolve().relative_to(_REPO).as_posix()
    register = workflow_dispatcher_handler.REGISTER_PATH.resolve().relative_to(_REPO).as_posix()
    assert (version, register) == (role_rel("ducklake_version"), role_rel("schedules"))


def test_leg_module_is_repository_only() -> None:
    rel = "scripts/checks/hygiene/_config_role_reads.py"
    table = release_table.load(_REPO / CLS_PATH)
    row = table.resolve(rel)
    assert row is not None and row.kind == "bucket" and row.bucket == "repository_only"
    assert row.reason is not None
    assert row.reason["repository_only"] == "upstream_release_qa" and "rec-6110" in row.reason["why"]
