"""Mirror tests for scripts/checks/contracts/validate_persona_contract_guidance.py (rec-5694).

The rules of the record have their own tests in tests/persona_contracts/test_guidance_file_evidence.py; these cover which
personas the check asks and what it reads at the merge-base.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.checks import registry
from scripts.checks.contracts import validate_persona_contract_guidance as check
from scripts.persona_contracts import guidance_file_evidence
from scripts.personas import execute
from tests.persona_contracts import fixture_tree as ft


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    check.validate_persona_contract_guidance(failed, root)
    return failed


def _set_slots(root: Path, slots: list[str]) -> None:
    def edit(contract: dict[str, Any]) -> None:
        contract["guidance_slots"] = slots

    ft.edit_contract(root, edit, rerender=True)


def test_only_a_reviewer_with_a_file_slot_is_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = ft.build_tree(tmp_path)
    monkeypatch.setattr(guidance_file_evidence, "evidence_failures", lambda root, persona, base_show: [persona])
    assert _run(root) == []
    _set_slots(root, [])
    assert _run(root) == []
    _set_slots(root, ["project_guidance"])
    assert _run(root) == [ft.PERSONA]


def test_an_unreadable_index_fails(tmp_path: Path) -> None:
    root = ft.build_tree(tmp_path)
    (root / ft.INDEX_REL).write_text("personas: [", encoding="utf-8")
    assert len(_run(root)) == 1


def test_an_unreadable_contract_fails(tmp_path: Path) -> None:
    root = ft.build_tree(tmp_path)
    contract = root / execute.CONTRACTS / f"{ft.PERSONA}.yaml"
    contract.write_text("a: [", encoding="utf-8")
    assert len(_run(root)) == 1


def test_the_check_runs_in_both_tiers() -> None:
    name = "validate_persona_contract_guidance"
    for sequence in (registry.pre_sequence(), registry.full_sequence()):
        assert name in {getattr(step, "name", step) for step in sequence}


def test_base_text_comes_from_the_merge_base(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True)

    git("init", "-q")
    assert check._base_show(tmp_path, "a.md") is None
    (tmp_path / "a.md").write_text("old\n", encoding="utf-8")
    git("add", "a.md")
    git("-c", "commit.gpgsign=false", "commit", "-qm", "one")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    (tmp_path / "a.md").write_text("new\n", encoding="utf-8")
    assert check._base_show(tmp_path, "a.md") == "old\n"
    assert check._base_show(tmp_path, "b.md") is None
