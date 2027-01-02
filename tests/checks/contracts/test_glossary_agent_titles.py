"""The titles of the shipped agents, and the drift-check AWS role's title in live text (Decision 240)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts import validate_glossary

_REPO = Path(__file__).resolve().parents[3]
_TITLES = {
    "plan_agent": "planning agent",
    "implement_agent": "implementation agent",
    "plan_critic": "plan critic",
    "decision_scout": "decision scout",
    "code_reviewer": "code reviewer",
}
_ROLE_FILES = (
    ".github/workflows/security-detector-liveness.yml",
    ".github/workflows/terraform-*.yml",
    "docs/contracts/terraform-personal-cd.yaml",
    "scripts/checks/iam_tf/*.py",
    "terraform/personal/*.tf",
)
# A name in code or an AWS name keeps its spelling, and so do an amendment_log row and the role's AWS description.
_KEPT = re.compile(
    r"^ROLE_PLANNER = .*$"
    r"|[\w./*-]*(?:[_-]planner|planner[_-])[\w.*-]*"
    r"|^amendment_log:\n(?:(?:[ #].*)?\n)*"
    r"|^ +description += .*$",
    re.I | re.M,
)


def _role_called_planner(text: str) -> list[str]:
    return [line.strip() for line in _KEPT.sub("", text).splitlines() if re.search(r"\bplanners?\b", line, re.I)]


def test_each_shipped_agent_has_one_glossary_title() -> None:
    contracts = _REPO / "docs/contracts"
    terms = yaml.safe_load((contracts / "glossary.yaml").read_text(encoding="utf-8"))["terms"]
    registry = (contracts / "executor-personas.yaml").read_text(encoding="utf-8")
    assert [key for key in _TITLES if f"- persona: {key}\n" not in registry] == []
    assert {key: terms.get(key, {}).get("written") for key in _TITLES} == _TITLES
    assert _TITLES.keys() <= set(validate_glossary._TERM_KEYS)


@pytest.mark.parametrize("pattern", _ROLE_FILES)
def test_live_text_never_calls_the_drift_check_role_the_planner(pattern: str) -> None:
    files = sorted(_REPO.glob(pattern))
    assert files
    found = {str(p.relative_to(_REPO)): _role_called_planner(p.read_text(encoding="utf-8")) for p in files}
    assert {rel: lines for rel, lines in found.items() if lines} == {}


@pytest.mark.parametrize("line", ["# the planner role", "# Planner role (drift)", 'print("PASS: planner holds")'])
def test_role_prose_is_found(line: str) -> None:
    assert _role_called_planner(line) == [line]


@pytest.mark.parametrize(
    "text",
    ["role/agent-platform-github-ci-planner", "github_ci_planner policy", 'ROLE_PLANNER = "planner"']
    + ["amendment_log:\n  - {summary: the planner role}\n", '  description = "GitHub Actions planner: drift"'],
)
def test_names_and_records_are_kept(text: str) -> None:
    assert _role_called_planner(text) == []
