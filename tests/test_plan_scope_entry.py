"""The shape rules of a declared folder move in a plan's scope rows (rec-6324), driven through PlanDocument."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from scripts.checks._source_roots import SourceRootsError
from scripts.roadmap import plan_scope_entry
from scripts.roadmap.plan_document import PlanDocument
from tests.fixtures.plan_document_helpers import _base

_DELETE = {"file": "cfg/old/", "action": "Delete", "purpose": "move", "moved_to": "cfg/new/"}
_CREATE = {"file": "cfg/new/", "action": "Create", "purpose": "move"}


def _doc(*rows: dict) -> dict:
    doc = copy.deepcopy(_base())
    doc["scope"] = [copy.deepcopy(r) for r in rows]
    return doc


def _refused(*rows: dict) -> str:
    with pytest.raises(ValidationError) as err:
        PlanDocument.model_validate(_doc(*rows))
    return str(err.value)


def test_valid_move_rows_validate() -> None:
    doc = PlanDocument.model_validate(_doc({**_DELETE, "old_path_kept_in": ["docs/x.md"]}, _CREATE))
    assert doc.scope[0].moved_to == "cfg/new/" and doc.scope[0].old_path_kept_in == ["docs/x.md"]


def test_moved_to_needs_delete_folder_row() -> None:
    assert "Delete row on a folder" in _refused({**_DELETE, "action": "Modify"}, _CREATE)
    assert "Delete row on a folder" in _refused({**_DELETE, "file": "cfg/old"}, _CREATE)


def test_moved_to_needs_matching_create_row() -> None:
    assert "needs a Create row" in _refused(_DELETE)
    assert "needs a Create row" in _refused(_DELETE, {**_CREATE, "file": "cfg/other/"})


def test_nested_or_equal_folders_refused() -> None:
    inner = {**_DELETE, "moved_to": "cfg/old/in/"}
    assert "equal or nested" in _refused(inner, {**_CREATE, "file": "cfg/old/in/"})
    assert "equal or nested" in _refused({**_DELETE, "moved_to": "cfg/old/"}, {**_CREATE, "file": "cfg/old/"})
    assert "equal or nested" in _refused(
        {**_DELETE, "file": "cfg/old/in/", "moved_to": "cfg/old/"}, {**_CREATE, "file": "cfg/old/"}
    )


def test_unsafe_folder_refused() -> None:
    assert "must end in /" in _refused({**_DELETE, "moved_to": "cfg/new"}, {**_CREATE, "file": "cfg/new"})
    for bad in ("/abs/", "a/../b/", "a/*/", "a/?/", "a/[x]/"):
        assert "no .. part or glob" in _refused({**_DELETE, "moved_to": bad}, {**_CREATE, "file": bad})
    assert "no .. part or glob" in _refused({**_DELETE, "file": "/", "moved_to": "cfg/new/"}, _CREATE)


def test_kept_in_needs_moved_to() -> None:
    row = {"file": "a.py", "action": "Modify", "purpose": "p", "old_path_kept_in": ["x.md"]}
    assert "needs moved_to" in _refused(row)


def test_kept_in_entry_shape_refused() -> None:
    assert "must be a file path" in _refused({**_DELETE, "old_path_kept_in": ["docs/"]}, _CREATE)
    assert "must be a file path" in _refused({**_DELETE, "old_path_kept_in": ["docs/*.md"]}, _CREATE)


def test_unset_fields_are_omitted_from_dump() -> None:
    plain = PlanDocument.model_validate(_base()).model_dump()["scope"]
    assert plain == _base()["scope"]
    dumped = PlanDocument.model_validate(_doc(_DELETE, _CREATE)).model_dump()["scope"]
    assert dumped[0]["moved_to"] == "cfg/new/" and "old_path_kept_in" not in dumped[0] and "moved_to" not in dumped[1]


@pytest.mark.parametrize("name", ["scripts.checks.registry", "src.common.config", "tests.fixtures.x", "ontheloop.checks.a"])
def test_new_imports_accept_every_first_party_package(name: str) -> None:
    doc = PlanDocument.model_validate(
        _doc({"file": "scripts/a.py", "action": "Modify", "purpose": "p", "new_imports": [name]})
    )
    assert doc.scope[0].new_imports == [name]


@pytest.mark.parametrize("name", ["scripts", "yaml.safe_load", "ontheloop.a-b", "scripts..a", "packages.ontheloop"])
def test_new_imports_refuse_other_names(name: str) -> None:
    row = {"file": "scripts/a.py", "action": "Modify", "purpose": "p", "new_imports": [name]}
    assert "is not a first-party module" in _refused(row)


def test_new_imports_are_refused_with_the_reason_when_no_source_roots_are_declared(monkeypatch: pytest.MonkeyPatch) -> None:
    def undeclared(_root: object) -> None:
        raise SourceRootsError("[tool.mypy] files is not declared")

    monkeypatch.setattr(plan_scope_entry, "require_source_roots", undeclared)
    row = {"file": "scripts/a.py", "action": "Modify", "purpose": "p", "new_imports": ["scripts.a"]}
    assert "[tool.mypy] files is not declared" in _refused(row)
