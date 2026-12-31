"""Failure text of validate_sloc_limits says decompose first (Decision 128, rec-5568)."""

from pathlib import Path

import pytest

from scripts.checks.sloc.sloc_limits import validate_sloc_limits
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project


def _violation_line(tmp_path: Path, capsys: pytest.CaptureFixture[str], budget: int | None, sloc: int) -> str:
    root = make_fixture_project(tmp_path)
    scripts_dir = root / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "big_module.py").write_text("x = 1\n" * sloc, encoding="utf-8")
    checks_dir = root / "ontheloop/checks"
    checks_dir.mkdir(parents=True, exist_ok=True)
    if budget is not None:
        (checks_dir / "sloc_budgets.yaml").write_text(f"budgets:\n  scripts/big_module.py: {budget}\n", encoding="utf-8")
    with use_project(root):
        failed: list[str] = []
        validate_sloc_limits(failed)
    assert failed == ["SLOC limits (Decision 43)"]
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "big_module.py" in ln and ln.startswith("  - ")]
    assert len(lines) == 1
    return lines[0]


def test_unregistered_oversize_says_decompose_and_cites_decision_128(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    line = _violation_line(tmp_path, capsys, None, 501)
    for phrase in ("Decision 128", "facade package", "decompose", "raise-approved"):
        assert phrase in line
    assert "register via" not in line
    assert "update-sloc-budgets" not in line


def test_over_budget_says_decompose_and_names_raise_marker(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    line = _violation_line(tmp_path, capsys, 600, 601)
    for phrase in ("Decision 128", "facade package", "decompose", "raise-approved"):
        assert phrase in line
    assert "raise the budget" not in line
    assert "update-sloc-budgets" not in line


def test_oversize_file_is_refused_with_the_current_why(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    line = _violation_line(tmp_path, capsys, None, 501)
    assert (
        "Why: code files have at most 500 lines of code, so agents can read any of them whole and no system is needed "
        "to pick out the relevant parts. Reconsider once agents can do that by themselves, and maintaining the limit "
        "becomes a disproportionate overhead." in line
    )
    assert "lower-tier" not in line
