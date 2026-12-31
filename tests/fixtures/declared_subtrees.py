"""A sample contracts tree with one declared sub-tree, and the cases of the project's own part of its index (rec-7809)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.paths import role_rel

ROW: dict[str, Any] = {
    "path": "sub/",
    "index": "idx.yaml",
    "evaluator": "some_check",
    "extensions": [".yaml", ".txt"],
    "members_key": "members",
    "member_fields": ["contract", "rendered"],
}
_OWN_MEMBER = "members: [{contract: docs/contracts/sub/own.yaml}]\n"

# (own part's text, or None for no file; row overrides; the finding expected, or None for a clean tree)
OWN_PART_CASES: list[tuple[str | None, dict[str, str], str | None]] = [
    (_OWN_MEMBER, {}, None),
    (None, {}, "own.yaml is not listed"),
    ("a: [", {}, "could not be read or parsed"),
    ("- a\n", {}, "has no members list"),
    ("{}", {}, "has no members list"),
    (_OWN_MEMBER, {"instance_role": "no_such_role"}, "'no_such_role' is no path role"),
]


def tree(tmp_path: Path, index_overrides: dict[str, Any] | None = None) -> Path:
    cdir = tmp_path / "contracts"
    (cdir / "sub" / "rendered").mkdir(parents=True)
    index: dict[str, Any] = {
        "contract": {"id": "idx", "class": "D", "evaluator": {"check": "some_check"}},
        "members": [{"contract": "docs/contracts/sub/a.yaml", "rendered": "docs/contracts/sub/rendered/a.txt"}],
    }
    index.update(index_overrides or {})
    (cdir / "idx.yaml").write_text(yaml.safe_dump(index), encoding="utf-8")
    (cdir / "sub" / "a.yaml").write_text("persona: a\n", encoding="utf-8")
    (cdir / "sub" / "rendered" / "a.txt").write_text("text\n", encoding="utf-8")
    return cdir


def with_own_part(tmp_path: Path, text: str | None) -> tuple[Path, dict[str, Any]]:
    """A tree whose sub-tree holds a second member that only the project's own part of the index lists."""
    cdir = tree(tmp_path / "docs")
    (cdir / "sub" / "own.yaml").write_text("persona: own\n", encoding="utf-8")
    if text is not None:
        own = tmp_path / role_rel("persona_index_instance")
        own.parent.mkdir(parents=True)
        own.write_text(text, encoding="utf-8")
    return cdir, {**ROW, "instance_role": "persona_index_instance"}
