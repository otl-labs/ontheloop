"""Each section of the code review diff opens with a heading the code_reviewer contract names."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import git_contents, review_context, route
from src.persona_backends.contract import load

CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "contracts" / "personas" / "code_reviewer.yaml"
ITEMS: list[dict[str, Any]] = [
    {"filename": "a.py", "status": "modified"},
    {"filename": "new.py", "status": "added"},
    {"filename": "gone.py", "status": "removed"},
    {"filename": "to.py", "status": "renamed", "previous_filename": "from.py"},
    {"filename": "copy.py", "status": "copied", "previous_filename": "a.py"},
    {"filename": "tool.sh", "status": "changed"},
    {"filename": "raw.bin", "status": "added"},
    {"filename": "wide.txt", "status": "added"},
    {"filename": "data/new/", "status": route.MOVED_UNCHANGED, "previous_filename": "data/old/", "count": 3},
]
OLD = {"a.py": b"1\n", "gone.py": b"g\n", "from.py": b"s\n", "tool.sh": b"echo\n"}
NEW = {
    "a.py": b"2\n",
    "new.py": b"n\n",
    "to.py": b"s\nt\n",
    "copy.py": b"1\n3\n",
    "tool.sh": b"echo\n",
    "raw.bin": b"\xff\xfe",
    "wide.txt": b"x" * (git_contents.LINE_LIMIT + 1),
}


def _headings() -> tuple[str, ...]:
    rows = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["budget"]["whole_reads"]
    return tuple(next(row["headings"] for row in rows if row["blob"] == "diff"))


def test_code_reviewer_requires_the_whole_diff_for_a_proceed() -> None:
    assert load(CONTRACT).whole_reads == (("diff", ("diff --git ", "moved unchanged: "), ("PROCEED",)),)


@pytest.mark.parametrize("item", ITEMS, ids=lambda item: item["status"] + ":" + item["filename"])
def test_each_diff_section_starts_with_a_declared_heading(item: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    base: git_contents.Tree = dict.fromkeys(OLD, ("100644", "0" * 40, "blob"))
    head: git_contents.Tree = {path: ("100755" if path == "tool.sh" else "100644", "1" * 40, "blob") for path in NEW}
    monkeypatch.setenv("PERSONA_SNAPSHOT", "unused")
    monkeypatch.setattr(review_context, "_old_content", lambda repo, path, tree, token, deadline: OLD.get(path))
    monkeypatch.setattr(review_context, "_new_content", lambda path, tree, root: NEW.get(path))
    section, _ = review_context._diff("o/r", [item], base, head, None)
    headings = _headings()
    lines = section.split("\n")
    assert lines[0].startswith(headings), lines[0]
    assert not [line for line in lines[1:] if line.startswith(headings)]


def test_an_unchanged_entry_writes_no_section(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_SNAPSHOT", "unused")
    assert review_context._diff("o/r", [{"filename": "kept", "status": "unchanged"}], {}, {}, None)[0] == ""


def test_a_review_that_ended_unread_gets_the_one_re_run() -> None:
    command = (CONTRACT.parents[3] / ".claude" / "commands" / "plan.md").read_text(encoding="utf-8")
    lane = command.split("### Actions critique lane", 1)[1]
    assert 'That list also holds "failed: changes_unread".' in lane
