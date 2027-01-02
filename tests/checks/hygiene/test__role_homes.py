"""Mirror tests for scripts/checks/hygiene/_role_homes.py: which path role table a row belongs in (rec-6813)."""

from __future__ import annotations

import importlib
import subprocess
from pathlib import Path

import pytest

from scripts.checks.contracts import release_table
from scripts.checks.hygiene import _manifest
from scripts.checks.hygiene import _role_homes as leg

_REPO = Path(__file__).resolve().parents[3]
SHIPPED = "packages/ontheloop-py/src/ontheloop/paths/roles.yaml"
OWN = "ontheloop/paths/roles.yaml"
ROOTS = "roots: {project: project_root, instance: instance_root, release: release_root}\n"
BASE = {
    SHIPPED: ROOTS + "roles:\n  plans: {root: project, path: docs/plans/, required: true}\n",
    OWN: "roles:\n  mine: {root: instance, path: mine.yaml, required: true}\n",
    "docs/contracts/release-classification.yaml": (
        "directories:\n  scripts/: core_engine\n  scripts/own/: repository_only\nfiles: {}\n"
    ),
    "scripts/ship.py": 'from scripts.paths import role\nX = role("plans")\n',
    "scripts/own/m.py": 'from scripts.paths import role\nX = role("mine")\n',
}


def _run(tmp_path: Path, files: dict[str, str | None]) -> list[str]:
    root = tmp_path / "repo"
    root.mkdir()
    for rel, text in {**BASE, **files}.items():
        if text is not None:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    failed: list[str] = []
    leg.check_role_homes(root, failed)
    return failed


def test_live_tables_pass() -> None:
    failed: list[str] = []
    leg.check_role_homes(_REPO, failed)
    assert failed == []


def test_the_shipped_tables_ship_and_their_contract_does_not() -> None:
    table = release_table.load(_REPO / release_table.CONTRACT_REL)
    want = {
        SHIPPED: "release_schema_defaults",
        "packages/ontheloop-py/src/ontheloop/paths/files.yaml": "release_schema_defaults",
        "docs/contracts/path-roles.yaml": "repository_only",
        "scripts/checks/hygiene/_role_homes.py": "repository_only",
    }
    rows = {rel: table.resolve(rel) for rel in want}
    assert {rel: row.bucket for rel, row in rows.items() if row is not None} == want


def test_rows_in_their_own_tables_pass(tmp_path: Path) -> None:
    assert _run(tmp_path, {}) == []


@pytest.mark.parametrize(
    "text",
    [
        'from scripts.paths import role\nX = role("mine")\n',
        'from scripts.paths import role_rel\nX = role_rel("mine")\n',
        'from scripts import paths\nX = paths.role("mine")\n',
        'from scripts.paths import role_table\nX = role_table()["mine"].path\n',
        'import scripts.paths.roles as r\nX = r.role("mine")\n',
        'from scripts.paths import role as path_role\nX = path_role("mine")\n',
        'from scripts.paths import role\nX = role(name="mine")\n',
        'from scripts.paths import role_table\nX = role_table().get("mine")\n',
        'from scripts.paths import role_table as t\nX = t()["mine"]\n',
        'from .paths import role\nX = role("mine")\n',
        'from . import paths\nX = paths.role("mine")\n',
    ],
)
def test_shipping_module_asking_for_a_project_role_fails(tmp_path: Path, text: str) -> None:
    failed = _run(tmp_path, {"scripts/new.py": text})
    assert len(failed) == 1 and "scripts/new.py ships and asks for mine" in failed[0] and SHIPPED in failed[0]


def test_shipped_role_no_shipping_module_names_fails(tmp_path: Path) -> None:
    failed = _run(tmp_path, {"scripts/ship.py": "X = 1\n", "scripts/own/m.py": BASE["scripts/ship.py"]})
    assert len(failed) == 1 and "no shipping module names plans" in failed[0] and OWN in failed[0]


def test_a_name_passed_through_a_variable_keeps_a_shipped_row(tmp_path: Path) -> None:
    text = 'from scripts.paths import role\nNAMES = ("plans",)\nX = [role(n) for n in NAMES]\n'
    assert _run(tmp_path, {"scripts/ship.py": text}) == []


def test_a_same_named_call_without_the_resolver_does_not_count(tmp_path: Path) -> None:
    text = 'paths = 1\ndef role(n):\n    return n\nX = role("mine")\n'
    assert _run(tmp_path, {"scripts/new.py": text}) == []


def test_release_role_needs_no_reader(tmp_path: Path) -> None:
    rows = BASE[SHIPPED] + "  svd: {root: release, path: config/svd.yaml, required: true}\n"
    assert _run(tmp_path, {SHIPPED: rows}) == []


def test_unparseable_module_is_left_to_the_other_legs(tmp_path: Path) -> None:
    assert _run(tmp_path, {"scripts/bad.py": "from scripts.paths import role\ndef (\n"}) == []


def test_tree_without_a_shipped_table_is_silent(tmp_path: Path) -> None:
    assert _run(tmp_path, {SHIPPED: None}) == []


def test_tree_without_a_project_table_passes(tmp_path: Path) -> None:
    assert _run(tmp_path, {OWN: None}) == []


@pytest.mark.parametrize("path", [SHIPPED, OWN, "docs/contracts/release-classification.yaml"])
def test_unreadable_table_is_one_finding(tmp_path: Path, path: str) -> None:
    failed = _run(tmp_path, {path: "a: [unclosed\n"})
    assert len(failed) == 1 and failed[0].startswith("role homes: cannot read the tables")


def test_file_location_check_runs_this_leg_and_selects_on_both_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Path] = []
    monkeypatch.setattr(leg, "check_role_homes", lambda root, failed: seen.append(root))
    check = importlib.import_module("scripts.checks.hygiene.validate_file_location_roots")
    monkeypatch.setattr(check._common, "status_diff_base", lambda root: "HEAD")
    check.validate_file_location_roots([], root=_REPO)
    assert seen == [_REPO]
    globs = next(e for e in _manifest.ENTRIES if e.name == "validate_file_location_roots").pre_globs or ()
    assert {SHIPPED, OWN} <= set(globs)


_MANIFEST = "scripts/checks/a/_manifest.py"


def _entry(*globs: str) -> str:
    return "ENTRIES = (Entry(name='n', pre_globs=(" + "".join(f"{g!r}, " for g in globs) + ")),)\n"


@pytest.mark.parametrize(
    ("glob", "form"),
    [
        ("docs/LOG.md", "role:log"),
        ("docs/plans/**", "role:plans/**"),
        ("docs/plans/PLAN-*.yaml", "role:plans/PLAN-*.yaml"),
        ("docs/plans/deep/x/**", "role:deep/x/**"),
    ],
)
@pytest.mark.parametrize("rel", [_MANIFEST, "scripts/checks/_schema.py"])
def test_a_pattern_that_copies_a_role_path_fails_and_names_the_form(tmp_path: Path, rel: str, glob: str, form: str) -> None:
    rows = BASE[SHIPPED] + (
        "  log: {root: project, path: docs/LOG.md, required: true}\n"
        "  deep: {root: project, path: docs/plans/deep/, required: true}\n"
    )
    text = _entry(glob) if rel == _MANIFEST else f"X_GLOBS: tuple[str, ...] = ({glob!r},)\n"
    failed = _run(tmp_path, {SHIPPED: rows, "scripts/ship.py": SHIP_ALL, rel: text})
    assert len(failed) == 1 and f"{rel} copies a role's path" in failed[0] and f"write {form!r}, not {glob!r}" in failed[0]


SHIP_ALL = 'from scripts.paths import role\nX = [role("plans"), role("log"), role("deep")]\n'


def test_a_directory_role_path_written_without_a_tail_fails_and_names_the_form(tmp_path: Path) -> None:
    failed = _run(tmp_path, {_MANIFEST: _entry("docs/plans/")})
    assert len(failed) == 1 and "write 'role:plans/**', not 'docs/plans/'" in failed[0]


@pytest.mark.parametrize("glob", ["docs/**", "docs/plansX/a.md", "**/plans/**"])
def test_a_pattern_that_no_role_path_covers_passes(tmp_path: Path, glob: str) -> None:
    assert _run(tmp_path, {_MANIFEST: _entry(glob)}) == []


@pytest.mark.parametrize("root", ["runtime", "release"])
def test_a_pattern_under_a_role_outside_the_project_tree_stays_as_written(tmp_path: Path, root: str) -> None:
    roots = ROOTS.replace("roots: {", "roots: {runtime: runtime_root, ")
    rows = BASE[SHIPPED].replace(ROOTS, roots) + f"  out: {{root: {root}, path: logs/, required: false}}\n"
    ship = 'from scripts.paths import role\nX = [role("plans"), role("out")]\n'
    assert _run(tmp_path, {SHIPPED: rows, "scripts/ship.py": ship, _MANIFEST: _entry("logs/a.jsonl")}) == []


def test_a_shipping_manifest_keeps_the_path_of_a_project_role(tmp_path: Path) -> None:
    assert _run(tmp_path, {_MANIFEST: _entry("ontheloop/mine.yaml")}) == []
    (tmp_path / "second").mkdir()
    failed = _run(tmp_path / "second", {_MANIFEST: _entry("role:mine")})
    assert len(failed) == 1 and f"{_MANIFEST} ships and asks for mine" in failed[0]


def test_a_manifest_that_does_not_ship_names_a_project_role(tmp_path: Path) -> None:
    release = BASE["docs/contracts/release-classification.yaml"].replace(
        "  scripts/own/", "  scripts/checks/a/: repository_only\n  scripts/own/"
    )
    rows = {"docs/contracts/release-classification.yaml": release}
    failed = _run(tmp_path, {**rows, _MANIFEST: _entry("ontheloop/mine.yaml")})
    assert len(failed) == 1 and "write 'role:mine'" in failed[0]
    (tmp_path / "second").mkdir()
    assert _run(tmp_path / "second", {**rows, _MANIFEST: _entry("role:mine")}) == []


def test_a_role_pattern_in_a_shipping_manifest_keeps_the_shipped_row(tmp_path: Path) -> None:
    assert _run(tmp_path, {"scripts/ship.py": "X = 1\n", _MANIFEST: _entry("role:plans/**")}) == []
# timing trial, never merged
