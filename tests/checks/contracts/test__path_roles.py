"""Mirror tests for scripts/checks/contracts/_path_roles.py (rec-5908, rec-6813)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts._path_roles import check_path_roles
from tests.fixtures.project_root import make_fixture_project, project_file_rel

_REPO = Path(__file__).resolve().parents[3]
_ROLES = "packages/ontheloop-py/src/ontheloop/paths/roles.yaml"
_OWN = "ontheloop/paths/roles.yaml"
_CONTRACT = "docs/contracts/path-roles.yaml"
_FILES = "packages/ontheloop-py/src/ontheloop/paths/files.yaml"
_COPIED = (
    _ROLES,
    _OWN,
    _CONTRACT,
    _FILES,
    "docs/contracts/release-classification.yaml",
    "config/release/classification_rows.yaml",
)


def _tree(tmp_path: Path) -> Path:
    root = make_fixture_project(tmp_path)
    for rel in _COPIED:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_REPO / rel, root / rel)
    for row in [r for t in (_ROLES, _OWN) for r in yaml.safe_load((root / t).read_text(encoding="utf-8"))["roles"].values()]:
        base = root / Path(project_file_rel()).parent if row["root"] == "instance" else root
        target = base / row["path"]
        if row["path"].endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
    return root


def _edit(root: Path, fn, rel: str = _ROLES) -> None:  # type: ignore[no-untyped-def]
    path = root / rel
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(body)
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")


def _add(root: Path, name: str, row: dict[str, object], make: str | None = None) -> None:
    _edit(root, lambda b: b["roles"].update({name: row}))
    _edit(root, lambda b: b.update(roles=dict(sorted(b["roles"].items()))))
    if make:
        target = root / make
        target.mkdir(parents=True, exist_ok=True) if make.endswith("/") else (
            target.parent.mkdir(parents=True, exist_ok=True),
            target.touch(),
        )


def _joined(findings: list[str]) -> str:
    return "\n".join(findings)


def test_live_table_passes() -> None:
    assert check_path_roles(_REPO) == []


@pytest.mark.parametrize("table", [_ROLES, _OWN])
def test_unsorted_roles_is_a_finding(tmp_path: Path, table: str) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b.update(roles=dict(reversed(list(b["roles"].items())))), table)
    assert f"not sorted by name in {table}" in _joined(check_path_roles(root))


@pytest.mark.parametrize("rel", [_ROLES, _CONTRACT])
def test_extra_top_level_key_is_a_finding(tmp_path: Path, rel: str) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b.update(extra=1), rel)
    assert "unexpected top-level key 'extra'" in _joined(check_path_roles(root))


def test_orphan_semantics_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b["semantics"].update(ghost="x"), _CONTRACT)
    assert "'ghost' names no body key" in _joined(check_path_roles(root))


def test_missing_semantics_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b["semantics"].pop("required"), _CONTRACT)
    assert "'required' has no semantics entry" in _joined(check_path_roles(root))


def test_missing_required_file_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "docs/DECISIONS.md").unlink()
    assert "required role decisions" in _joined(check_path_roles(root))


def test_directory_role_on_a_file_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "docs/plans").rmdir()
    (root / "docs/plans").touch()
    assert "required role plans" in _joined(check_path_roles(root))


def test_parse_error_is_one_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / _ROLES).write_text("roots: {}\n", encoding="utf-8")
    findings = check_path_roles(root)
    assert len(findings) == 1 and "path-roles" in findings[0]


def test_absent_table_is_one_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / _ROLES).unlink()
    findings = check_path_roles(root)
    assert len(findings) == 1 and findings[0].startswith("path-roles:")


def test_contract_must_name_where_the_tables_sit(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b["tables"].update(shipped="docs/contracts/elsewhere.yaml"), _CONTRACT)
    assert "path-roles.yaml tables must be" in _joined(check_path_roles(root))


@pytest.mark.parametrize("text", [None, "- a\n", "a: [unclosed\n"])
def test_unreadable_contract_is_a_finding(tmp_path: Path, text: str | None) -> None:
    root = _tree(tmp_path)
    target = root / _CONTRACT
    target.unlink() if text is None else target.write_text(text, encoding="utf-8")
    assert any("path-roles.yaml" in f for f in check_path_roles(root))


def test_project_table_is_optional(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / _OWN).unlink()
    assert check_path_roles(root) == []


def test_project_table_redefining_a_shipped_role_is_one_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b["roles"].update(plans={"root": "project", "path": "p/", "required": False}), _OWN)
    findings = check_path_roles(root)
    assert len(findings) == 1 and "redefines the shipped roles plans" in findings[0]


def test_project_table_rows_are_checked(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    rows = yaml.safe_load((root / _OWN).read_text(encoding="utf-8"))["roles"]
    name, row = next(
        (n, r) for n, r in rows.items() if r["required"] and r["root"] == "instance" and not r["path"].endswith("/")
    )
    (root / "ontheloop" / row["path"]).unlink()
    assert f"required role {name}" in _joined(check_path_roles(root))


def test_table_is_read_fresh(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    assert check_path_roles(root) == []
    _edit(root, lambda b: b.update(extra=1))
    assert check_path_roles(root) != []


@pytest.mark.parametrize(
    ("root_name", "path", "ok"),
    [
        ("project", "scripts/checks/", False),
        ("project", "scripts/checks/sloc/", False),
        ("project", "scripts/ci_rca/", False),
        ("project", "config/sensitive_value_detectors.yaml", False),
        ("project", "config/", False),
        ("instance", "config/sensitive_value_detectors.yaml", False),
        ("project", ".claude/settings.json", True),
        ("project", "ontheloop/.local/state.yaml", False),
        ("project", "nowhere/unclassified.txt", False),
        ("project", "docs/DECISIONS.md", True),
        ("project", "scripts/", False),
        ("project", "src/data/", False),
        ("project", "terraform/", True),
        ("release", "config/sensitive_value_detectors.yaml", True),
        ("release", "docs/DECISIONS.md", False),
        ("release", "scripts/ci_rca/", False),
        ("release", "docs/plans/", False),
        ("release", "config/", False),
        ("runtime", "anything/at/all.txt", True),
    ],
)
def test_classification_outcomes(tmp_path: Path, root_name: str, path: str, ok: bool) -> None:
    root = _tree(tmp_path)
    classification = root / "config/release/classification_rows.yaml"
    body = yaml.safe_load(classification.read_text(encoding="utf-8"))
    body["files"]["ontheloop/config/sensitive_value_detectors.yaml"] = "release_schema_defaults"
    classification.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    _edit(root, lambda b: b["roots"].setdefault("instance", "instance_root"))
    _add(root, "probe", {"root": root_name, "path": path, "required": False})
    findings = [f for f in check_path_roles(root) if "role probe" in f]
    assert (findings == []) is ok, findings


def test_non_mapping_semantics_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b.update(semantics="x"), _CONTRACT)
    assert "semantics must be a mapping" in _joined(check_path_roles(root))


def test_unreadable_classification_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / "docs/contracts/release-classification.yaml").unlink()
    assert "cannot read release classification" in _joined(check_path_roles(root))


def test_a_path_without_a_row_names_the_rows_file(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    rows = root / "config/release/classification_rows.yaml"
    rows.write_text("exact_only: []\ndirectories: {}\nfiles: {}\n", encoding="utf-8")
    assert "is unclassified in config/release/classification_rows.yaml" in _joined(check_path_roles(root))


def test_missing_project_root_is_a_finding(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / project_file_rel()).unlink()
    assert "no project root" in _joined(check_path_roles(root)) or "holds no" in _joined(check_path_roles(root))


def test_instance_and_project_role_on_one_target_refused(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _edit(root, lambda b: b["roots"].setdefault("instance", "instance_root"))
    _add(root, "x", {"root": "instance", "path": "x.md", "required": False})
    _add(root, "y", {"root": "project", "path": "ontheloop/x.md", "required": False})
    found = [f for f in check_path_roles(root) if "name one target" in f]
    assert len(found) == 1 and "x" in found[0] and "y" in found[0]


def test_release_and_project_role_on_one_path_pass(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _add(root, "a_rel", {"root": "release", "path": "config/z.yaml", "required": False})
    _add(root, "a_proj", {"root": "project", "path": "config/z.yaml", "required": False})
    assert not [f for f in check_path_roles(root) if "name one target" in f]
