"""Tests for validate_prompt_files() (VTS-08: rescoped to .github/prompts/scheduled/;
SGE-06: size ceiling over the governed .prompt.md directory; the executor's directory left with it, rec-5868)."""

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import _common, registry, validation_result
from scripts.checks.prompts.validate_prompt_files import (
    _MAX_PROMPT_LINES,
    _SIZE_GOVERNED_PROMPT_DIRS,
    validate_prompt_files,
)

# 3 header lines ("# t", "", "## s") + 2998 filler lines = 3,001 raw lines: one over the ceiling.
_OVERSIZED_PROMPT = "# t\n\n## s\n" + "x\n" * 2998
# 3 header lines + 2997 filler lines = exactly 3,000 raw lines: the boundary, still compliant.
_AT_LIMIT_PROMPT = "# t\n\n## s\n" + "x\n" * 2997


def _write_scheduled(tmp_path: Path, name: str, content: str) -> Path:
    prompts_dir = tmp_path / ".github" / "prompts" / "scheduled"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    f = prompts_dir / name
    f.write_text(content, encoding="utf-8")
    return f


class TestValidatePromptFiles:
    """Tests for validate_prompt_files() against the scheduled-prompt structural contract."""

    def test_passes_with_h1_and_section(self, tmp_path: Path) -> None:
        """A well-formed scheduled prompt (H1 + a '## ' section) passes with no errors."""
        _write_scheduled(tmp_path, "ok.prompt.md", "# ok\n\n## Instructions\n\ndo the thing\n")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == []

    def test_fails_when_no_prompt_files_found(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Acceptance criterion: a zero-file result fails loudly (the old "All 0 ... passed" no-op is gone).

        Pins the scheduled directory by path.
        """
        (tmp_path / ".github" / "prompts" / "scheduled").mkdir(parents=True)
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == ["Prompt file validation"]
        out = capsys.readouterr().out
        assert "no *.prompt.md files found under " in out
        assert str(tmp_path / ".github" / "prompts" / "scheduled") in out

    def test_fails_when_h1_missing(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _write_scheduled(tmp_path, "bad.prompt.md", "## Instructions\n\nno title here\n")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == ["Prompt file validation"]
        out = capsys.readouterr().out
        assert "missing H1 title line" in out

    def test_fails_when_section_missing(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _write_scheduled(tmp_path, "bad.prompt.md", "# bad\n\nno section headers at all\n")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == ["Prompt file validation"]
        out = capsys.readouterr().out
        assert "missing at least one '## ' section" in out

    def test_fails_on_dead_relative_reference(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _write_scheduled(
            tmp_path,
            "bad.prompt.md",
            "# bad\n\n## Instructions\n\nsee [other](../missing-file.md) for detail\n",
        )
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == ["Prompt file validation"]
        out = capsys.readouterr().out
        assert "dead reference '" in out

    def test_passes_on_live_relative_reference(self, tmp_path: Path) -> None:
        """A relative reference that resolves to a real file is not flagged as dead."""
        (tmp_path / ".github" / "prompts").mkdir(parents=True)
        (tmp_path / ".github" / "prompts" / "sibling.md").write_text("x", encoding="utf-8")
        _write_scheduled(
            tmp_path,
            "ok.prompt.md",
            "# ok\n\n## Instructions\n\nsee [other](../sibling.md) for detail\n",
        )
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == []

    def test_no_longer_requires_frontmatter_or_intent_section(self, tmp_path: Path) -> None:
        """NOTE 1: the VS-Code-format assertions (YAML frontmatter / name / description /
        inline model / '## Intent') are removed -- a plain H1 + '## ' section file with none
        of that passes clean."""
        _write_scheduled(tmp_path, "plain.prompt.md", "# plain\n\n## Output\n\nno frontmatter, no Intent section\n")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == []

    def test_live_surface_passes_with_nonzero_count(self) -> None:
        """Substantive rec-2396 closure evidence: the real .github/prompts/scheduled/ tree
        (unmocked _common.ROOT) validates clean with a non-zero file count."""
        prompts_dir = _common.ROOT / ".github" / "prompts" / "scheduled"
        assert list(prompts_dir.glob("*.prompt.md")), "expected a non-empty live scheduled-prompt surface"

        failed: list[str] = []
        validate_prompt_files(failed)
        assert failed == []


class TestPromptSizeLimit:
    """SGE-06: the raw-line size ceiling (Decision 43) fires, and only strictly above it."""

    def test_fails_on_oversized_scheduled_prompt(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """A 3,001-raw-line, otherwise-valid scheduled prompt fails on size alone."""
        _write_scheduled(tmp_path, "big.prompt.md", _OVERSIZED_PROMPT)
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == ["Prompt file validation"]
        out = capsys.readouterr().out
        assert ".github/prompts/scheduled/big.prompt.md : 3001 raw lines exceeds the 3000-line limit" in out

    def test_passes_at_exactly_the_line_limit(self, tmp_path: Path) -> None:
        """Exactly 3,000 raw lines is compliant (strict `>`, not `>=`)."""
        _write_scheduled(tmp_path, "boundary.prompt.md", _AT_LIMIT_PROMPT)
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            validate_prompt_files(failed)
        assert failed == []


class TestPromptSizeLiveSurface:
    """Second-tier anti-vacuity anchor: the constant is aimed at something real in the live tree."""

    def test_governed_dirs_are_non_empty_on_the_live_tree(self) -> None:
        for dir_parts in _SIZE_GOVERNED_PROMPT_DIRS:
            prompts_dir = _common.ROOT.joinpath(*dir_parts)
            count = len(list(prompts_dir.glob("*.prompt.md")))
            assert count > 0, f"expected a non-empty *.prompt.md surface under {prompts_dir}"

    def test_live_tree_max_raw_lines_is_under_the_limit(self) -> None:
        max_lines = 0
        for dir_parts in _SIZE_GOVERNED_PROMPT_DIRS:
            prompts_dir = _common.ROOT.joinpath(*dir_parts)
            for f in prompts_dir.glob("*.prompt.md"):
                max_lines = max(max_lines, len(f.read_text(encoding="utf-8").splitlines()))
        assert max_lines < _MAX_PROMPT_LINES

    def test_limit_matches_decision_43_row(self) -> None:
        assert _MAX_PROMPT_LINES == 3000


class TestPromptFilesAccountingDeclaration:
    """The check declares how many .prompt.md files it read, so a run is never recorded as undeclared."""

    @staticmethod
    def _run(tmp_path: Path) -> tuple[list[str], registry._Declaration | None]:
        registry.pop_declaration()
        failed: list[str] = []
        with patch("scripts.checks._common.ROOT", tmp_path):
            validate_prompt_files(failed)
        return failed, registry.pop_declaration()

    @staticmethod
    def _outcome(tmp_path: Path) -> registry.CheckOutcome:
        validation_result._OUTCOMES.clear()
        try:
            with patch("scripts.checks._common.ROOT", tmp_path):
                validation_result.dispatch_recording("validate_prompt_files", [], validate_prompt_files)
            (outcome,) = validation_result._OUTCOMES
        finally:
            validation_result._OUTCOMES.clear()
        return outcome

    def test_declares_every_prompt_file_across_both_governed_dirs(self, tmp_path: Path) -> None:
        _write_scheduled(tmp_path, "a.prompt.md", "# a\n\n## s\n")
        _write_scheduled(tmp_path, "b.prompt.md", "# b\n\n## s\n")
        failed, declaration = self._run(tmp_path)
        assert failed == []
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 2, "prompt_files")

    def test_declared_count_tracks_the_input(self, tmp_path: Path) -> None:
        _write_scheduled(tmp_path, "a.prompt.md", "# a\n\n## s\n")
        _, first = self._run(tmp_path)
        _write_scheduled(tmp_path, "b.prompt.md", "# b\n\n## s\n")
        _write_scheduled(tmp_path, "c.prompt.md", "# c\n\n## s\n")
        _, second = self._run(tmp_path)
        assert first is not None and second is not None
        assert (first.count, second.count) == (1, 3)

    def test_files_outside_the_prompt_glob_are_not_counted(self, tmp_path: Path) -> None:
        _write_scheduled(tmp_path, "a.prompt.md", "# a\n\n## s\n")
        _write_scheduled(tmp_path, "notes.md", "# not a prompt\n")
        _write_scheduled(tmp_path, "c.txt", "body\n")
        _, declaration = self._run(tmp_path)
        assert declaration is not None
        assert declaration.count == 1

    def test_failing_prompt_is_counted_as_examined(self, tmp_path: Path) -> None:
        _write_scheduled(tmp_path, "bad.prompt.md", "no title, no section\n")
        _write_scheduled(tmp_path, "c.prompt.md", "# c\n\n## s\n")
        failed, declaration = self._run(tmp_path)
        assert failed == ["Prompt file validation"]
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 2, "prompt_files")

    def test_oversized_prompt_is_counted_as_examined(self, tmp_path: Path) -> None:
        _write_scheduled(tmp_path, "ok.prompt.md", "# ok\n\n## s\n")
        _write_scheduled(tmp_path, "big.prompt.md", _OVERSIZED_PROMPT)
        failed, declaration = self._run(tmp_path)
        assert failed == ["Prompt file validation"]
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 2, "prompt_files")

    def test_populated_tree_is_recorded_enforced(self, tmp_path: Path) -> None:
        _write_scheduled(tmp_path, "a.prompt.md", "# a\n\n## s\n")
        _write_scheduled(tmp_path, "c.prompt.md", "# c\n\n## s\n")
        outcome = self._outcome(tmp_path)
        assert (outcome.status, outcome.examined_count, outcome.examined_unit) == ("enforced", 2, "prompt_files")

    def test_empty_tree_declares_zero_and_is_recorded_failed(self, tmp_path: Path) -> None:
        """Zero files can never be recorded vacuous: the empty-governed-directory guard fails first."""
        failed, declaration = self._run(tmp_path)
        assert failed == ["Prompt file validation"]
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 0, "prompt_files")
        assert self._outcome(tmp_path).status == "failed"

    def test_real_tree_declares_exactly_the_live_prompt_population(self) -> None:
        expected = sum(
            len(list(_common.ROOT.joinpath(*dir_parts).glob("*.prompt.md"))) for dir_parts in _SIZE_GOVERNED_PROMPT_DIRS
        )
        registry.pop_declaration()
        failed: list[str] = []
        validate_prompt_files(failed)
        declaration = registry.pop_declaration()
        assert failed == []
        assert declaration is not None
        assert (declaration.kind, declaration.unit) == ("examined", "prompt_files")
        assert declaration.count == expected and expected > 0
