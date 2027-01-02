"""rec-5722: a change to the code reviewer's own rules has an owner line in .github/CODEOWNERS."""

from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath

import pytest

from scripts.persona_contracts.guidance_owners import OWNERS, owned

ROOT = Path(__file__).resolve().parents[1]
PERSONAS = "docs/contracts/personas/"
SKILL = ".claude/skills/code-review/"
PIN = "config/persona_image.yaml"
NAMED = {f"{PERSONAS}code_reviewer.yaml", f"{PERSONAS}rendered/code_reviewer.txt", f"{SKILL}SKILL.md", PIN}


def _is_rule(path: str) -> bool:
    prompt = path.startswith(PERSONAS) and PurePosixPath(path).stem == "code_reviewer"
    return prompt or path.startswith(SKILL) or path == PIN


def _rules() -> list[str]:
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
    return [path for path in listed.stdout.splitlines() if _is_rule(path)]


def _unowned(owners: str) -> list[str]:
    return [path for path in _rules() if not owned(path, owners)]


def _owners() -> str:
    return (ROOT / OWNERS).read_text(encoding="utf-8")


def test_the_reviewers_own_rules_need_the_owners_review() -> None:
    assert NAMED <= set(_rules())
    assert _unowned(_owners()) == []


@pytest.mark.parametrize("path", sorted(NAMED))
def test_a_dropped_owner_line_is_named(path: str) -> None:
    kept = "\n".join(line for line in _owners().splitlines() if not owned(path, line))
    assert _unowned(kept) == [rule for rule in _rules() if rule == path or (path.startswith(SKILL) and rule.startswith(SKILL))]
