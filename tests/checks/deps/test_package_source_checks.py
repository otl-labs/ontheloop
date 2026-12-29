"""Every check that reads the repository's own source also reads a nested source root (rec-6827)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import dead_code_detector, test_coverage_checker, validate
from scripts.checks import _common, _scaffolding, registry
from scripts.checks._schema import PACKAGE_GLOBS
from scripts.checks.ci_guards import (
    validate_persona_github_agnosticism,
    validate_trusted_plan_environment,
    validate_workflow_dependency_install,
)
from scripts.checks.contracts import validate_table_registration
from scripts.checks.hygiene import (
    validate_episode_lookup_projection,
    validate_status_line_emitters,
    validate_vacuity_justified,
)
from scripts.checks.hygiene.validate_subprocess_encoding import validate_subprocess_encoding
from scripts.checks.hygiene.validate_sys_executable import validate_sys_executable
from scripts.checks.misc import validate_capture_coverage
from scripts.checks.misc.validate_invariants import validate_invariants
from scripts.checks.ops_governance import validate_recs_read_topology
from scripts.checks.ops_governance.validate_acceptance_literals import validate_acceptance_literals
from scripts.checks.ops_governance.validate_decisions_local_writes import validate_decisions_local_writes
from scripts.checks.ops_governance.validate_rec_write_paths import validate_rec_write_paths
from scripts.checks.ops_governance.validate_warehouse_write_sources import validate_warehouse_write_sources
from scripts.checks.sloc.complexity import validate_complexity
from scripts.checks.verification import validate_red_case_floor, validate_weakening_candidates
from tests.fixtures.declared_testpaths import declare_source_roots

PACKAGE = "packages/ontheloop-py/src/ontheloop"
MODULE = "ontheloop.area.probe"
PROBE = f"{PACKAGE}/area/probe.py"


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    declare_source_roots(tmp_path, "scripts", "src", PACKAGE)
    for init in ("scripts", "src", PACKAGE, f"{PACKAGE}/area"):
        (tmp_path / init).mkdir(parents=True, exist_ok=True)
        (tmp_path / init / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / PROBE).write_text("LIMIT = 1\n", encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(test_coverage_checker, "ROOT", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    ("check", "line"),
    [
        (validate_subprocess_encoding, 'subprocess.run(["x"], text=True)'),
        (validate_sys_executable, 'subprocess.run(["python", "x.py"])'),
        (validate_invariants, 'subprocess.run(["claude", "-p", "@prompt.md"])'),
        (validate_acceptance_literals, 'REC = {"acceptance": "the rec\'s condition clears and it closes automatically."}'),
        (validate_decisions_local_writes, 'DECISIONS_JSONL.open("a")'),
        (validate_rec_write_paths, 'RECS_JSONL.open("a")'),
        (validate_warehouse_write_sources, 'writer.write("ops_recommendations", {})'),
    ],
    ids=lambda v: getattr(v, "__name__", ""),
)
def test_a_bad_line_in_the_package_fails_the_check(
    tree: Path, check: Callable[[list[str]], None], line: str, capsys: pytest.CaptureFixture[str]
) -> None:
    failed: list[str] = []
    check(failed)
    assert failed == []
    (tree / PROBE).write_text(f"import subprocess\n\n{line}\n", encoding="utf-8")
    check(failed)
    assert failed and PROBE in capsys.readouterr().out


def test_scanners_list_the_package_module(tree: Path) -> None:
    assert tree / PROBE in set(validate_episode_lookup_projection._iter_source_files(tree))
    (tree / PROBE).write_text("def go(emit_status):\n    emit_status()\n", encoding="utf-8")
    assert PROBE in validate_status_line_emitters._load_modules([])
    assert PROBE in validate_capture_coverage._py_files(tree)
    assert PROBE in validate_recs_read_topology._walk(tree)
    assert tree / PROBE in dead_code_detector._gather_grep_surfaces(tree)


def test_a_package_import_name_resolves_to_its_file(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate_workflow_dependency_install, "current", lambda: SimpleNamespace(project_root=tree))
    assert validate_persona_github_agnosticism._module_file(tree, MODULE) == tree / PROBE
    assert validate_workflow_dependency_install._module_to_path(MODULE, tree) == tree / PROBE
    assert validate_table_registration._module_dotted_to_path(tree, MODULE) == tree / PROBE
    assert dead_code_detector._module_to_file(MODULE, tree) == tree / PROBE

    (tree / "scripts/user.py").write_text("import ontheloop.area.probe\nimport yaml\n", encoding="utf-8")
    assert validate_workflow_dependency_install._top_level_third_party_roots(tree / "scripts/user.py") == {"yaml"}
    assert MODULE in {d["name"] for d in dead_code_detector.detect(tree)["low_confidence_dynamically_referenced"]}


def test_a_table_created_in_the_package_must_be_registered(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ddl = 'LAKE = "lake"\nNAME = "ops_new"\nDDL = f"CREATE TABLE {LAKE}.{NAME} (id TEXT)"\n'
    (tree / PROBE).write_text(ddl, encoding="utf-8")
    failed: list[str] = []
    validate_table_registration.validate_table_registration(failed, known_tables=set(), catalog_alias="lake")
    assert failed and PROBE in capsys.readouterr().out


def test_the_complexity_report_measures_the_package(tree: Path) -> None:
    for n in range(12):
        (tree / PACKAGE / f"small_{n}.py").write_text("", encoding="utf-8")
    (tree / PROBE).write_text("\n".join(f"def f{n}(): ..." for n in range(30)), encoding="utf-8")
    assert [w["file"] for w in validate_complexity([])] == [PROBE]


def test_the_plan_environment_follows_the_package(tree: Path) -> None:
    guard = validate_trusted_plan_environment
    assert guard._executed_paths([("run", f"python3 -I -m {MODULE} --x", None)]) == [PROBE]
    found = guard._imported_paths(f"import {MODULE}\n", lambda rel: "" if rel == PROBE else None)
    assert found == {f"{PACKAGE}/__init__.py", f"{PACKAGE}/area/__init__.py", PROBE}


def test_a_package_check_mirror_is_found(tree: Path) -> None:
    mirror = tree / "tests/area/test_probe.py"
    mirror.parent.mkdir(parents=True)
    mirror.write_text("", encoding="utf-8")
    assert validate_red_case_floor._mirror_test_files(MODULE) == [mirror]


@pytest.mark.parametrize("declaring_side", ["base", "head"])
def test_a_changed_package_constant_is_a_weakening_candidate(tree: Path, declaring_side: str) -> None:
    declared = (tree / "pyproject.toml").read_text(encoding="utf-8")
    texts = {"base": {PROBE: "LIMIT = 1\n"}, "head": {PROBE: "LIMIT = 9\n"}}
    texts[declaring_side]["pyproject.toml"] = declared
    found = validate_weakening_candidates.find_candidates([("M", PROBE)], texts["base"].get, texts["head"].get)
    assert [c.path for c in found] == [PROBE]


def test_a_changed_package_file_counts_as_source_for_the_vacuity_rule(tree: Path) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run([*git, *args], cwd=tree, check=True)
    (tree / PROBE).write_text("LIMIT = 2\n", encoding="utf-8")
    subprocess.run([*git, "commit", "-q", "-a", "-m", "change"], cwd=tree, check=True)
    assert validate_vacuity_justified._base_free_oracle(tree) == ([PROBE], None)


def test_lint_and_the_coverage_floor_name_the_package() -> None:
    assert f"{PACKAGE}/".startswith(tuple(_scaffolding._LINT_TARGETS))
    assert f"--cov={PACKAGE}" in _scaffolding._build_unit_test_cmd()


@pytest.mark.parametrize(
    "name",
    [
        "validate_acceptance_literals",
        "validate_decisions_local_writes",
        "validate_episode_lookup_projection",
        "validate_invariants",
        "validate_rec_write_paths",
        "validate_sys_executable",
        "validate_table_registration",
        "validate_warehouse_write_sources",
    ],
)
def test_a_package_change_runs_the_scanner_on_a_pull_request(name: str) -> None:
    assert set(PACKAGE_GLOBS) <= set(registry._ALL_ENTRIES[name].pre_globs)


@pytest.mark.parametrize("name", ["validate_persona_github_agnosticism", "validate_trusted_plan_environment"])
@pytest.mark.parametrize("changed", [PROBE, "pyproject.toml"])
def test_a_package_change_runs_the_closure_guards_on_a_pull_request(name: str, changed: str) -> None:
    globs = registry._ALL_ENTRIES[name].pre_globs
    assert globs is not None and validate._should_run_in_pre(globs, [changed], True)
    assert not validate._should_run_in_pre(globs, ["docs/PROJECT_CONTEXT.md"], True)
