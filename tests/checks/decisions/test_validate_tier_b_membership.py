"""Mirror test for scripts/checks/decisions/validate_tier_b_membership.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _common, registry
from scripts.checks.decisions import tier_b_membership as membership
from scripts.checks.decisions.validate_tier_b_membership import FIX_THE_SOURCE, validate_tier_b_membership
from scripts.decisions.ids import load_id_grammar

_DOCUMENT = {
    "schema_version": 1,
    "decisions": [{"id": "otl-010", "via": ["check:a"], "optional": False}],
    "undeclared": ["check:z"],
}


@pytest.fixture
def tree(tmp_path, monkeypatch):
    target = tmp_path / membership.LIST_REL
    target.parent.mkdir(parents=True)
    target.write_text(membership.render(_DOCUMENT), encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(membership, "current", lambda: (_DOCUMENT, []))
    return target


def _run(base_text: str | None) -> list[str]:
    failed: list[str] = []
    validate_tier_b_membership(failed, base_text)
    return failed


def test_a_current_list_passes(tree) -> None:
    assert _run("undeclared: ['check:z', 'check:y']") == []


def test_a_stale_or_missing_list_fails_naming_the_command(tree) -> None:
    tree.write_text("decisions: []\n", encoding="utf-8")
    assert [membership.REGENERATE in line for line in _run("undeclared: ['check:z']")] == [True]
    tree.unlink()
    assert [membership.REGENERATE in line for line in _run("undeclared: ['check:z']")] == [True]


def test_a_newly_undeclared_shipping_check_fails(tree) -> None:
    assert _run("undeclared: []") == [
        "Tier B membership: check:z ships but does not declare what it enforces: add @enforces(..., why=...)"
    ]


@pytest.mark.parametrize("text", ["undeclared: 3", "- 1", "{", "other: 1"])
def test_an_unreadable_base_list_is_reported_not_failed(tree, text: str, capsys) -> None:
    assert _run(text) == []
    assert "comparison skipped" in capsys.readouterr().out


def test_no_base_or_an_absent_base_list_is_reported_not_failed(tree, monkeypatch, capsys) -> None:
    monkeypatch.setattr(_common, "status_diff_base", lambda: None)
    assert _run(None) == []
    monkeypatch.setattr(_common, "status_diff_base", lambda: "HEAD")
    monkeypatch.setattr(_common, "run", lambda *a, **k: type("R", (), {"returncode": 128, "stdout": ""})())
    assert _run(None) == []
    out = capsys.readouterr().out
    assert "no diff base" in out and "list absent at base" in out


def test_the_base_list_is_read_from_the_diff_base(tree, monkeypatch) -> None:
    shown = type("R", (), {"returncode": 0, "stdout": "undeclared: []\n"})()
    monkeypatch.setattr(_common, "status_diff_base", lambda: "abc123")
    monkeypatch.setattr(_common, "run", lambda args, **k: shown if args[2] == f"abc123:{membership.LIST_REL}" else None)
    assert [line.startswith("Tier B membership: check:z ships") for line in _run(None)] == [True]


def test_problems_and_unreadable_sources_fail(tree, monkeypatch) -> None:
    monkeypatch.setattr(membership, "current", lambda: (_DOCUMENT, ["check:a: broken"]))
    assert _run("undeclared: ['check:z']") == ["Tier B membership: check:a: broken"]


@pytest.mark.parametrize("missing", [membership.INCLUDE_REL, membership.INDEX_REL, membership.CORPUS_REL])
def test_an_unreadable_source_fails_by_name_and_declares_a_skip(tmp_path, monkeypatch, missing: str) -> None:
    for rel, text in [
        (membership.INCLUDE_REL, "include: []\n"),
        (membership.INDEX_REL, '{"decisions": []}'),
        (membership.CORPUS_REL, ""),
    ]:
        if rel != missing:
            path = tmp_path / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(membership, "check_mechanisms", lambda table: [])
    monkeypatch.setattr(membership.release_table, "load", lambda: None)
    monkeypatch.setattr(membership, "load_id_grammar", load_id_grammar)
    skips: list[str] = []
    monkeypatch.setattr(registry, "skipped", skips.append)
    [failure] = _run(None)
    assert Path(missing).name in failure and failure.endswith(FIX_THE_SOURCE)
    assert len(skips) == 1


def test_it_runs_in_both_tiers() -> None:
    for sequence in (registry.pre_sequence(), registry.full_sequence()):
        assert "validate_tier_b_membership" in {step.name for step in sequence if step.kind == "check"}
