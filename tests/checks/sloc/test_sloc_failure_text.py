"""Failure text of validate_sloc_limits says decompose first (Decision 128, rec-5568)."""

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks.sloc.sloc_limits import validate_sloc_limits


def _violation_line(tmp_path: Path, capsys: pytest.CaptureFixture[str], budget: int | None, sloc: int) -> str:
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "big_module.py").write_text("x = 1\n" * sloc, encoding="utf-8")
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    if budget is not None:
        (config_dir / "sloc_budgets.yaml").write_text(f"budgets:\n  scripts/big_module.py: {budget}\n", encoding="utf-8")
    with patch("scripts.checks._common.ROOT", tmp_path):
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
