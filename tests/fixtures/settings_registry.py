"""A tmp root holding the settings registry, its homes file and everything validate_project_configuration reads.

Every path the rows and roles name exists, so a case that edits one field fails for that field alone.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks.contracts.validate_project_configuration import validate_project_configuration
from scripts.personas import persona_index

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "docs/contracts/project-configuration.yaml"
FILES = "packages/ontheloop-py/src/ontheloop/paths/files.yaml"
ROLES = ("packages/ontheloop-py/src/ontheloop/paths/roles.yaml", "ontheloop/paths/roles.yaml")
HOMES = "ontheloop/settings/current_homes.yaml"
_COPIED = (
    CONTRACT,
    HOMES,
    "docs/contracts/ports.yaml",
    "docs/contracts/path-roles.yaml",
    FILES,
    *ROLES,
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
_TOUCHED = (".claude/settings.json", ".claude/hooks/merge_gate.py")


def touch(root: Path, rel: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch()


def build_root(tmp_path: Path) -> Path:
    for rel in _COPIED:
        src = REPO / rel
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, tmp_path / rel)
    for rel in _TOUCHED:
        touch(tmp_path, rel)
    body = yaml.safe_load((REPO / CONTRACT).read_text(encoding="utf-8"))
    for setting in body["settings"]:
        for reader in setting.get("readers", []):
            if "/" in reader:
                touch(tmp_path, reader)
    files = yaml.safe_load((REPO / FILES).read_text(encoding="utf-8"))["files"]
    (tmp_path / files["project_file"]).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / files["project_file"]).write_text("schema_version: 1\n", encoding="utf-8")
    instance = Path(files["project_file"]).parent
    for role in [r for t in ROLES for r in yaml.safe_load((REPO / t).read_text(encoding="utf-8"))["roles"].values()]:
        rel = (instance / role["path"]).as_posix() if role["root"] == "instance" else role["path"]
        (tmp_path / rel).mkdir(parents=True, exist_ok=True) if rel.endswith("/") else touch(tmp_path, rel)
    return tmp_path


def mutate(root: Path, fn: Callable[[dict[str, Any]], None], rel: str = CONTRACT) -> None:
    path = root / rel
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def row(data: dict[str, Any], row_id: str) -> dict[str, Any]:
    return next(s for s in data["settings"] if s["id"] == row_id)


def expect_failure(root: Path, capsys: pytest.CaptureFixture[str], needle: str) -> None:
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == ["Project configuration contract"]
    assert needle in capsys.readouterr().out
