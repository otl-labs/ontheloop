"""Rule (r) of validate_project_configuration: the tracked settings file validates against the registry schema; and the
contract's files key, a copy, equals the path resolver's own table (rec-6813).

The tmp-root helper copies every input the check reads and touches every reader and role path, so each negative case
carries only its own finding and the green cases are green.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts.validate_project_configuration import validate_project_configuration
from scripts.personas import persona_index

_REPO = Path(__file__).resolve().parents[3]
_CONTRACT = "docs/contracts/project-configuration.yaml"
_FILES = "packages/ontheloop-py/src/ontheloop/paths/files.yaml"
_TABLES = ("packages/ontheloop-py/src/ontheloop/paths/roles.yaml", "ontheloop/paths/roles.yaml")
_COPIED = (
    _CONTRACT,
    "ontheloop/settings/current_homes.yaml",
    "docs/contracts/ports.yaml",
    "docs/contracts/path-roles.yaml",
    _FILES,
    *_TABLES,
    "docs/contracts/release-classification.yaml",
    "config/release/classification_rows.yaml",
    *persona_index.rels(),
    "docs/contracts/inference-provider.yaml",
    "docs/contracts/decision-entry.yaml",
    "docs/ROADMAP-PLATFORM.yaml",
    "docs/ROADMAP-PLATFORM-ARCHIVE.yaml",
    "docs/DECISIONS.md",
    "docs/DECISIONS_ARCHIVE.md",
    "scripts/AGENTS.md",
)
_LABEL = "Project configuration contract"
_SETTINGS = "ontheloop/project.yaml"


def _touch(root: Path, rel: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if rel.endswith("/"):
        target.mkdir(exist_ok=True)
    elif not target.exists():
        target.touch()


def _seed(tmp_path: Path) -> Path:
    for rel in _COPIED:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_REPO / rel, tmp_path / rel)
    contract = yaml.safe_load((_REPO / _CONTRACT).read_text(encoding="utf-8"))
    for row in contract["settings"]:
        for reader in row["readers"]:
            if "/" in reader:
                _touch(tmp_path, reader)
    for role in [r for t in _TABLES for r in yaml.safe_load((_REPO / t).read_text(encoding="utf-8"))["roles"].values()]:
        _touch(tmp_path, f"ontheloop/{role['path']}" if role["root"] == "instance" else role["path"])
    for rel in (".claude/settings.json", "scripts/aws_profile.py"):
        _touch(tmp_path, rel)
    (tmp_path / _SETTINGS).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / _SETTINGS).write_text("schema_version: 1\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _seed(tmp_path)


def _run(root: Path, capsys: pytest.CaptureFixture[str]) -> tuple[list[str], str]:
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    return failed, capsys.readouterr().out


def test_live_settings_file_validates(capsys: pytest.CaptureFixture[str]) -> None:
    failed: list[str] = []
    validate_project_configuration(failed)
    assert failed == []
    assert "PASS" in capsys.readouterr().out


def test_green_helper_root_is_green(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    failed, out = _run(root, capsys)
    assert failed == [], out


def test_a_broken_part_of_the_persona_index_fails_rule_l(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / persona_index.rels()[1]).write_text("personas: []\n", encoding="utf-8")
    failed, out = _run(root, capsys)
    assert failed and "cannot be read for rule (l)" in out and persona_index.rels()[1] in out


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("schema_version: 1\nnot_a_setting: 1\n", "ontheloop/project.yaml: not_a_setting: unknown key"),
        ("schema_version: 1\nports: {nosuchport: {adapter: x}}\n", "ports.nosuchport is not a port"),
        (
            "schema_version: 1\nports: {verdict_plane: {adapter: no_such_adapter}}\n",
            "ports.verdict_plane.adapter is not an adapter",
        ),
        ("project: {}\n", "missing 'schema_version'"),
        ("schema_version: 1\nschema_version: 1\n", "duplicate key 'schema_version'"),
        ("- a\n", "the top level must be a mapping"),
        ("", "the top level must be a mapping"),
    ],
)
def test_bad_settings_file_fails(root: Path, capsys: pytest.CaptureFixture[str], text: str, needle: str) -> None:
    (root / _SETTINGS).write_text(text, encoding="utf-8")
    failed, out = _run(root, capsys)
    assert failed == [_LABEL], out
    assert needle in out


def test_settings_rule_never_reads_local_root(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = root / "ontheloop" / ".local" / "config.yaml"
    clone.parent.mkdir(parents=True, exist_ok=True)
    clone.write_text("this: [is: not valid\n", encoding="utf-8")
    failed, out = _run(root, capsys)
    assert failed == [], out


@pytest.mark.parametrize(
    ("rel", "values", "needle"),
    [
        (_CONTRACT, {"files": {"project_file": "x.yaml"}}, f"files must equal {_FILES} files"),
        (_CONTRACT, {"files": None}, f"files must equal {_FILES} files"),
        (_FILES, {"extra": 1}, f"{_FILES} must hold exactly the keys files and contracts"),
    ],
)
def test_contract_files_copy_must_equal_the_table(
    root: Path, capsys: pytest.CaptureFixture[str], rel: str, values: dict[str, object], needle: str
) -> None:
    body = yaml.safe_load((root / rel).read_text(encoding="utf-8"))
    (root / rel).write_text(yaml.safe_dump({**body, **values}), encoding="utf-8")
    failed, out = _run(root, capsys)
    assert failed == [_LABEL], out
    assert needle in out


@pytest.mark.parametrize("files", [None, {"project_file": "x.yaml"}, {"project_file": 1, "local_root": "a/", "retired": []}])
def test_files_block_that_does_not_load_fails(root: Path, files: object) -> None:
    (root / _FILES).write_text(yaml.safe_dump({} if files is None else {"files": files}), encoding="utf-8")
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == ["Project configuration contract"]
