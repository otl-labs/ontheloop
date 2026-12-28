"""registry.entry_globs(): the one way to read an Entry's pre_globs for matching (docs/contracts/check-manifest.yaml)."""

from __future__ import annotations

import ast
from unittest.mock import patch

import pytest

from scripts.checks import _common, registry
from scripts.checks._schema import Entry
from scripts.checks.contracts._path_roles import instance_rel
from scripts.checks.deps import validate_pre_glob_closure as closure
from scripts.paths import ProjectRootNotFound, role_rel
from scripts.paths.roles import ROLES_REL, project_roles_rel

_READERS = {
    "scripts/checks/registry.py",
    "scripts/checks/verification/validate_tier_demotion_markers.py",
    "scripts/validate.py",
}


def _entry(*globs: str, name: str = "validate_probe") -> Entry:
    return Entry(name=name, module="scripts.checks.fake.validate_probe", pre=True, pre_globs=globs)


_RELS = {"log": "docs/LOG.md", "plans": "docs/plans/"}


def test_role_name_reads_only_the_role_form() -> None:
    assert registry.role_name("role:log") == "log"
    assert registry.role_name("role:plans/**") == "plans"
    assert registry.role_name("docs/role:log") is None
    assert registry.role_name("roles/**") is None


@pytest.mark.parametrize(
    ("glob", "want"),
    [
        ("docs/**", "docs/**"),
        ("role:log", "docs/LOG.md"),
        ("role:plans/**", "docs/plans/**"),
        ("role:plans/a/*.yaml", "docs/plans/a/*.yaml"),
    ],
)
def test_expand_gives_the_plain_glob(glob: str, want: str) -> None:
    assert registry.expand(glob, _RELS.__getitem__) == want


@pytest.mark.parametrize("glob", ["role:plans", "role:plans/", "role:log/", "role:log/**"])
def test_a_form_that_does_not_fit_the_role_is_refused(glob: str) -> None:
    with pytest.raises(registry.BadRoleGlob, match="tail"):
        registry.expand(glob, _RELS.__getitem__)


@pytest.mark.parametrize(
    "glob", ["role:plans//**", "role:plans/../x", "role:plans/./x", "role:plans/a//b", "Role:log", " role:log"]
)
def test_a_pattern_that_could_match_no_tracked_file_is_refused(glob: str) -> None:
    with pytest.raises(registry.BadRoleGlob):
        registry.expand(glob, _RELS.__getitem__)


def test_a_role_pattern_becomes_the_role_path() -> None:
    assert registry.entry_globs(_entry("a/**", "role:decisions")) == ("a/**", role_rel("decisions"))
    assert registry.entry_globs(Entry(name="n", module="m")) is None


@pytest.mark.parametrize("glob", ["role:nowhere", "role:plans", "role:decisions/**"])
def test_an_unresolvable_pattern_runs_the_check_on_every_change(glob: str, capsys: pytest.CaptureFixture[str]) -> None:
    entry = _entry("a/**", glob)
    assert registry.entry_globs(entry) is None
    assert "validate_probe runs on every change" in capsys.readouterr().err
    with (
        patch.dict(registry._ALL_ENTRIES, {entry.name: entry}),
        patch.object(registry, "_entries_by_domain", return_value={registry._PRE_DOMAIN_ORDER[0]: [entry]}),
        patch.object(registry, "_assert_weakening_gate_intact"),
    ):
        steps = {step.name: step for step in registry.pre_sequence()}
    assert steps[entry.name].pre_globs is None


def test_no_project_root_runs_the_check_on_every_change() -> None:
    with patch.object(registry, "role_rel", side_effect=ProjectRootNotFound("no root")):
        assert registry.entry_globs(_entry("role:decisions")) is None


def test_the_closure_audit_matches_the_resolved_glob_and_leaves_an_ungated_entry_alone() -> None:
    module = "scripts.checks.hygiene._role_homes"
    view = closure._closure_view(_common.ROOT)

    def uncovered(*globs: str) -> list[str]:
        entry = Entry(name="validate_probe", module=module, pre=True, pre_globs=globs)
        return closure._uncovered_and_suppressed(entry, view, _common.ROOT)[0]

    assert uncovered("role:plans/**")
    assert uncovered("scripts/**", "packages/**", "src/**", "role:plans/**") == []
    assert uncovered("role:nowhere") == []


def test_planned_edges_skip_an_entry_whose_pattern_cannot_resolve() -> None:
    module = "scripts.checks.hygiene._role_homes"

    def uncovered(glob: str) -> dict[str, list[str]]:
        entry = Entry(name="validate_probe", module=module, pre=True, pre_globs=(glob,))
        with patch.object(closure, "_gated_entries", return_value=[entry]):
            return closure.uncovered_after_edges(
                [(module, "planned.mod")], {"planned.mod": "scripts/planned.py"}, _common.ROOT
            )

    assert uncovered("role:plans/**") == {"validate_probe": ["scripts/planned.py"]}
    assert uncovered("role:nowhere") == {}


@pytest.mark.parametrize("name", ["validate_check_manifests", "validate_pre_glob_closure"])
def test_a_check_that_resolves_roles_runs_when_either_role_table_changes(name: str) -> None:
    globs = registry.entry_globs(registry._ALL_ENTRIES[name]) or ()
    for table in (ROLES_REL, project_roles_rel(instance_rel())):
        assert any(registry._pre_glob_match(table, glob) for glob in globs), table


def test_only_the_registry_the_driver_and_the_demotion_gate_read_raw_globs() -> None:
    """A raw read would match a role: token against file paths, find none, and skip the check without a word."""
    raw: set[str] = set()
    for path in sorted((_common.ROOT / "scripts").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        gate_tests = {
            id(side)
            for node in ast.walk(tree)
            if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.Is, ast.IsNot))
            for side in (node.left, *node.comparators)
        }
        reads = (
            n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "pre_globs" and id(n) not in gate_tests
        )
        if any(reads):
            raw.add(path.relative_to(_common.ROOT).as_posix())
    assert raw == _READERS
