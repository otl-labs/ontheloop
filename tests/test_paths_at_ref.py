"""Mirror of scripts/paths/at_ref.py."""

from __future__ import annotations

from scripts.paths.at_ref import FORMER, candidates_at, rel_in_table
from scripts.paths.roles import parse_roles

_HDR = "roots: {project: project_root, instance: instance_root}\nroles:\n"
_OLD = _HDR + "  verification_registry: {root: project, path: config/agent/verification_registry/, required: true}\n"
_NEW = _HDR + "  verification_registry: {root: instance, path: verification_registry/, required: true}\n"
_RUNTIME = "roots: {runtime: runtime_root}\nroles:\n  verification_registry: {root: runtime, path: x/, required: false}\n"
_HEAD = "ontheloop/verification_registry/"
_FORMER = FORMER["verification_registry"]


def test_ref_row_wins() -> None:
    assert candidates_at("verification_registry", _OLD, "ontheloop", _HEAD, "r") == [_FORMER]
    assert candidates_at("verification_registry", _NEW, "ontheloop", _HEAD, "r") == [_HEAD]
    assert rel_in_table(parse_roles(_NEW, "r"), "verification_registry", "") == "verification_registry/"


def test_no_table_gives_former_then_head() -> None:
    assert candidates_at("verification_registry", None, "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_missing_row_gives_former_then_head() -> None:
    table = "roots: {project: project_root}\nroles:\n  other: {root: project, path: a.yaml, required: true}\n"
    assert candidates_at("verification_registry", table, "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_other_root_gives_former_then_head() -> None:
    assert candidates_at("verification_registry", _RUNTIME, "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_role_without_former_gives_head_only() -> None:
    assert candidates_at("plans", None, "ontheloop", "docs/plans/", "r") == ["docs/plans/"]


def test_unparseable_table_falls_back() -> None:
    assert candidates_at("verification_registry", "roots: [", "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]
