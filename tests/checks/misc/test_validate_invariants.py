"""Tests for validate_invariants(): @file gotcha check."""

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import registry
from scripts.checks.misc.validate_invariants import validate_invariants
from tests.fixtures.declared_testpaths import declare_source_roots


@pytest.fixture(autouse=True)
def _declared_source_roots(tmp_path: Path) -> None:
    declare_source_roots(tmp_path)


class TestValidateInvariants:
    """Tests for validate_invariants(): @file gotcha check."""

    def test_passes_when_no_violations(self, tmp_path: Path) -> None:
        """No failures when no script carries an @file violation."""
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "other.py").write_text(
            'subprocess.run(["git", "status"])\n',
            encoding="utf-8",
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_invariants(failed)

        assert failed == []

    def test_fails_on_at_file_without_instruction(self, tmp_path: Path) -> None:
        """Fails when a script uses '-p', '@file' pattern without an instruction string."""
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "bad_script.py").write_text(
            'cmd.extend(["-p", f"@{some_file}"])\n',
            encoding="utf-8",
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_invariants(failed)

        assert "Invariant checks" in failed

    def test_passes_on_instruction_before_at_file(self, tmp_path: Path) -> None:
        """Does not flag a '-p' call list that carries an instruction before @file."""
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "good_script.py").write_text(
            'cmd.extend(["-p", "review this", f"@{some_file}"])\n',
            encoding="utf-8",
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_invariants(failed)

        assert failed == []

    def test_declares_every_scanned_script(self, tmp_path: Path) -> None:
        """Decision 170: the check declares how many scripts it scanned, a failing scan included."""
        (tmp_path / "scripts" / "pkg").mkdir(parents=True)
        (tmp_path / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (tmp_path / "scripts" / "pkg" / "b.py").write_text('cmd.extend(["-p", f"@{f}"])\n', encoding="utf-8")

        registry.pop_declaration()
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_invariants(failed)
        decl = registry.pop_declaration()

        assert failed == ["Invariant checks"]
        assert decl is not None
        assert (decl.kind, decl.count, decl.unit) == ("examined", 2, "scripts")
