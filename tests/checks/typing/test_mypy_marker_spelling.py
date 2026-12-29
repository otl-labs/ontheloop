"""rec-6257: the mypy baseline's raise gate takes raise-approved; the retired spelling is no marker."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks import _marker_guard
from scripts.checks.typing import mypy_baseline
from scripts.checks.typing.mypy_baseline import _BASELINE_HEADER, _SPEC
from tests.fixtures.project_root import fixture_project, with_own_roles  # noqa: F401

_RETIRED = "baseline" + "-raised"
_LIVE = "raise-approved"
_GRAMMAR_REL = "docs/contracts/marker-grammar.yaml"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _decisions(root: Path) -> None:
    _write(root, "docs/DECISIONS.md", "## Decision 161: Mypy baseline (Decided)\n\n**Decision:** Authorizes scripts/x.py.\n")


def _run_edits(root: Path, current: str, base: str) -> list[str]:
    with_own_roles(root)
    _write(root, "ontheloop/checks/mypy_baseline.yaml", current)
    _decisions(root)
    failed: list[str] = []
    mypy_baseline.validate_mypy_baseline_edits(failed, base_reader=lambda rel: base)
    return failed


def test_mypy_guard_takes_raise_approved_and_retired_spelling_is_gone() -> None:
    root = _repo_root()
    assert _SPEC.token == _LIVE
    grammar = yaml.safe_load((root / _GRAMMAR_REL).read_text(encoding="utf-8"))
    assert _RETIRED not in grammar["tokens"]
    used_by = grammar["tokens"][_LIVE]["used_by"]
    assert "validate_mypy_baseline_edits" in used_by
    assert "validate_structural_size_budget_raises" in used_by
    assert _RETIRED not in (root / _GRAMMAR_REL).read_text(encoding="utf-8").split("amendment_log:")[0]
    assert "# raise-approved: dec-NNN <reason>" in (root / "ontheloop/checks/mypy_baseline.yaml").read_text(encoding="utf-8")
    assert _RETIRED not in (root / "ontheloop/checks/mypy_baseline.yaml").read_text(encoding="utf-8")
    assert _RETIRED not in (root / "scripts/checks/typing/mypy_baseline.py").read_text(encoding="utf-8")
    header = (root / "ontheloop/checks/mypy_baseline.yaml").read_text(encoding="utf-8").split("entries:\n")[0] + "entries:\n"
    assert header == _BASELINE_HEADER


def test_extractor_parses_new_spelling_and_not_the_retired_one() -> None:
    extract = _marker_guard.make_flat_extractor(_LIVE, value_type=int)
    assert extract(f"  scripts/x.py: 5  # {_LIVE}: dec-161 reason\n")["scripts/x.py"].marker is not None
    assert extract(f"  scripts/x.py: 5  # {_RETIRED}: dec-161 reason\n")["scripts/x.py"].marker is None


def test_raise_on_retired_spelling_fails_closed(fixture_project: Path) -> None:  # noqa: F811
    failed = _run_edits(
        fixture_project,
        f"entries:\n  scripts/x.py: 10  # {_RETIRED}: dec-161 reason\n",
        "entries:\n  scripts/x.py: 5\n",
    )
    assert failed == [_SPEC.label]


def test_raise_on_new_spelling_passes_when_authorized(fixture_project: Path) -> None:  # noqa: F811
    failed = _run_edits(
        fixture_project,
        f"entries:\n  scripts/x.py: 10  # {_LIVE}: dec-161 reason\n",
        "entries:\n  scripts/x.py: 5\n",
    )
    assert failed == []


def test_present_new_spelling_marker_is_retroactively_scanned(fixture_project: Path) -> None:  # noqa: F811
    body = f"entries:\n  scripts/x.py: 5  # {_LIVE}: dec-999999 bogus\n"
    assert _run_edits(fixture_project, body, body) == [_SPEC.label]


def test_moved_from_proof_holds_under_new_spelling(fixture_project: Path) -> None:  # noqa: F811
    moved = f"entries:\n  scripts/new.py: 3  # {_LIVE}: dec-161 moved from scripts/old.py\n"
    assert _run_edits(fixture_project, moved, "entries:\n  scripts/old.py: 3\n") == []
    assert _run_edits(fixture_project, moved, "entries:\n  scripts/other.py: 3\n") == [_SPEC.label]
