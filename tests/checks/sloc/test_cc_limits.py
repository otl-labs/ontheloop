"""Tests for validate_cc_limits() -- Decision 43 cyclomatic-complexity gate."""

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import registry
from scripts.checks._syntax_nodes import nodes_and_parents
from scripts.checks.sloc import cc_limits
from scripts.checks.sloc.cc_limits import validate_cc_limits
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401


class TestValidateCcLimits:
    """Tests for validate_cc_limits() -- Decision 43 cyclomatic-complexity gate."""

    def test_catches_over_limit_function(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Functions exceeding 20 branches without waiver are flagged by name."""
        scripts_dir = tmp_path / "scripts"
        scripts_dir.mkdir()
        over_limit = scripts_dir / "big_func.py"
        branches = "\n".join(f"    if x == {i}: pass" for i in range(21))
        over_limit.write_text(f"def heavy_dispatch(x):\n{branches}\n", encoding="utf-8")

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_cc_limits(failed)

        assert len(failed) == 1
        assert "Cyclomatic complexity" in failed[0]
        captured = capsys.readouterr()
        assert "heavy_dispatch" in captured.out

    def test_allows_waivered_file(self, tmp_path: Path) -> None:
        """Files with waiver annotation in first 10 lines are skipped entirely."""
        scripts_dir = tmp_path / "scripts"
        scripts_dir.mkdir()
        waivered = scripts_dir / "waivered.py"
        branches = "\n".join(f"    if x == {i}: pass" for i in range(21))
        waivered.write_text(
            f"# complexity-waiver: decision-43\ndef heavy_dispatch(x):\n{branches}\n",
            encoding="utf-8",
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_cc_limits(failed)

        assert failed == []

    def test_allows_under_limit_function(self, tmp_path: Path) -> None:
        """Functions with 5 branches pass without waiver."""
        scripts_dir = tmp_path / "scripts"
        scripts_dir.mkdir()
        small = scripts_dir / "small_func.py"
        branches = "\n".join(f"    if x == {i}: pass" for i in range(5))
        small.write_text(f"def light_func(x):\n{branches}\n", encoding="utf-8")

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_cc_limits(failed)

        assert failed == []

    def test_one_pass_counts_a_nested_functions_branches_for_both(
        self, fixture_project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A tree is read once, however many functions it holds, and an inner branch counts for its outer function too."""
        inner = "\n".join(f"        if x == {i}: pass" for i in range(21))
        outer = "\n".join(f"    if x == {i}: pass" for i in range(4))
        (fixture_project / "nested.py").write_text(f"def outer(x):\n    def inner():\n{inner}\n{outer}\n", encoding="utf-8")
        walked: list[object] = []
        monkeypatch.setattr(cc_limits, "nodes_and_parents", lambda tree: walked.append(tree) or nodes_and_parents(tree))
        monkeypatch.setattr("ast.walk", None)

        failed: list[str] = []
        validate_cc_limits(failed)

        out = capsys.readouterr().out
        assert failed == ["Cyclomatic complexity limits (Decision 43)"]
        assert "nested.py::outer: 25 branches" in out and "nested.py::inner: 21 branches" in out
        assert len(walked) == 1

    def test_skips_init_files(self, tmp_path: Path) -> None:
        """__init__.py files are excluded from CC checks."""
        scripts_dir = tmp_path / "scripts"
        scripts_dir.mkdir()
        init_file = scripts_dir / "__init__.py"
        branches = "\n".join(f"    if x == {i}: pass" for i in range(21))
        init_file.write_text(f"def heavy_dispatch(x):\n{branches}\n", encoding="utf-8")

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_cc_limits(failed)

        assert failed == []

    def test_skips_unparsable_file_and_leaves_it_out_of_the_declaration(self, tmp_path: Path) -> None:
        """A file ast cannot parse is skipped, not crashed on, and its functions are not declared measured."""
        scripts_dir = tmp_path / "scripts"
        scripts_dir.mkdir()
        (scripts_dir / "broken.py").write_text("def broken(:\n", encoding="utf-8")
        (scripts_dir / "ok.py").write_text("def ok():\n    pass\n", encoding="utf-8")

        registry.pop_declaration()
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_cc_limits(failed)
        declaration = registry.pop_declaration()

        assert failed == []
        assert declaration is not None
        assert (declaration.count, declaration.unit) == (1, "functions")
