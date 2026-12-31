"""Writes one structural-size registry text as its two files: the class table and the repository's rosters."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.structural import _classify
from scripts.paths import role_rel, role_table

CLASS_TABLE = role_table()["structural_size_classes"].path


def write_registry(root: Path, text: str) -> None:
    """Each top-level block of `text` goes to the file that owns its key, markers and spacing kept; a deferral written
    inside a class row goes to the rosters."""
    parts: dict[str, list[str]] = {"structural_size_classes": [], "structural_size_budgets": []}
    for block in re.split(r"(?m)^(?=[a-z_]+:)", text):
        key = block.split(":", 1)[0]
        if key == "classes" and "defer_to_incumbent" in block:
            table = yaml.safe_load(block)
            deferrals = {r["slug"]: r.pop("defer_to_incumbent") for r in table["classes"] if "defer_to_incumbent" in r}
            parts["structural_size_budgets"].append(yaml.safe_dump({"defer_to_incumbent": deferrals}, sort_keys=False))
            block = yaml.safe_dump(table, sort_keys=False)
        parts["structural_size_budgets" if key in _classify._ROSTER_KEYS else "structural_size_classes"].append(block)
    for name, blocks in parts.items():
        path = root / (CLASS_TABLE if name == "structural_size_classes" else role_rel(name))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(blocks), encoding="utf-8")


def class_table_under_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read the class table under the patched project root when the test tree holds one, else the shipped table."""
    shipped = _classify.class_table_path

    def path() -> Path:
        own = _common.ROOT / CLASS_TABLE
        return own if own.is_file() else shipped()

    monkeypatch.setattr(_classify, "class_table_path", path)
