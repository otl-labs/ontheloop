"""Mirror tests for scripts/checks/contracts/_current_homes.py: rule (g) of validate_project_configuration."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts._current_homes import read_homes
from scripts.checks.contracts.validate_project_configuration import validate_project_configuration
from tests.fixtures.settings_registry import CONTRACT, FILES, HOMES, REPO, build_root, expect_failure, mutate

REGION = "clouds.aws.region"
MODEL = "ports.run_persona.litellm.model"
TOKEN = "ports.change_surface.github.token"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return build_root(tmp_path)


def _edit(root: Path, fn: Callable[[dict[str, Any]], Any]) -> None:
    path = root / HOMES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data["current_homes"])
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_rejects_this_repository_owning_item_that_does_not_resolve(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit(root, lambda h: h[REGION].update(owning_item="T9.99:c1"))
    expect_failure(root, capsys, "does not resolve")


def test_rejects_resolved_row_current_home_mismatch(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit(root, lambda h: h[REGION].update(status="resolved", current_home="wrong/path.yaml"))
    expect_failure(root, capsys, "does not match its local home")


def test_rejects_resolved_secret_row_with_non_null_current_home(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    entry = {"current_home": "somewhere.yaml", "status": "resolved", "owning_item": "T4.24:c16"}
    _edit(root, lambda h: h.update({TOKEN: entry}))
    expect_failure(root, capsys, "resolved secret/private row needs a null current_home")


def test_rejects_accepted_this_repository_without_dec_owner(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit(root, lambda h: h[MODEL].update(status="accepted", owning_item="T4.2"))
    expect_failure(root, capsys, "needs a dec-NNN owning_item")


def test_rejects_this_repository_null_current_home_without_note(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _edit(root, lambda h: h["ports.<port>.adapter"].update(note=None))
    expect_failure(root, capsys, "current_home null needs a non-empty note")


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (lambda h: h[REGION].update(owner="x"), "Extra inputs are not permitted"),
        (lambda h: h[REGION].update(status="moved"), "status: Input should be"),
        (lambda h: h.update({"clouds.gcp.region": None}), "current home clouds.gcp.region: names no setting of the registry"),
        (lambda h: h.pop(REGION), f"setting {REGION}: has no current_homes entry (null when unused)"),
        (lambda h: h.pop("project.root"), "setting project.root: has no current_homes entry (null when unused)"),
    ],
    ids=["extra", "status", "orphan", "missing", "missing_unused"],
)
def test_a_bad_entry_is_a_finding(
    root: Path, capsys: pytest.CaptureFixture[str], change: Callable[[dict[str, Any]], Any], needle: str
) -> None:
    _edit(root, change)
    expect_failure(root, capsys, needle)


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        (None, "current_homes.yaml: cannot be read (FileNotFoundError)"),
        ("current_homes: [unclosed\n", "current_homes.yaml: cannot parse"),
        ("current_homes: {}\n", "a non-empty mapping"),
    ],
    ids=["absent", "malformed", "empty"],
)
def test_an_unreadable_file_fails_the_check(
    root: Path, capsys: pytest.CaptureFixture[str], text: str | None, needle: str
) -> None:
    (root / HOMES).unlink()
    if text is not None:
        (root / HOMES).write_text(text, encoding="utf-8")
    expect_failure(root, capsys, needle)


def test_a_registry_row_may_not_carry_the_block_again(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mutate(root, lambda d: d["settings"][0].update(this_repository=None))
    expect_failure(root, capsys, "this_repository")


def test_homes_are_read_where_the_checked_trees_own_files_table_says(root: Path) -> None:
    mutate(root, lambda d: d["files"].update(project_file="elsewhere/project.yaml"), FILES)
    homes, findings = read_homes(root, [])
    assert homes == {} and len(findings) == 1 and "holds no elsewhere/project.yaml" in findings[0]


def test_resolved_row_home_reads_the_files_key(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mutate(root, lambda d: d["files"].update(project_file="ontheloop/other.yaml"), FILES)
    expect_failure(root, capsys, "holds no ontheloop/other.yaml")
    (root / "ontheloop/other.yaml").write_text("schema_version: 1\n", encoding="utf-8")
    expect_failure(root, capsys, f"setting {REGION}: resolved row's current_home does not match its local home")


def test_every_entry_reaches_the_rule(capsys: pytest.CaptureFixture[str]) -> None:
    failed: list[str] = []
    validate_project_configuration(failed)
    ids = {r["id"] for r in yaml.safe_load((REPO / CONTRACT).read_text(encoding="utf-8"))["settings"]}
    assert failed == [] and len(ids) > 20, capsys.readouterr().out
