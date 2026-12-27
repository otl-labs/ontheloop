"""Tests for check_claude_md_pointer_invariant()."""

import subprocess
from pathlib import Path
from unittest.mock import patch

from scripts.checks import _common, registry
from scripts.checks.contracts.validate_claude_md_pointer_invariant import (
    _tracked_entries,
    check_claude_md_pointer_invariant,
    check_folder_rule_pairs,
    validate_claude_md_pointer_invariant,
)


class TestClaudeMdPointerInvariant:
    """Tests for check_claude_md_pointer_invariant()."""

    def test_claude_md_pointer_happy_path(self, tmp_path: Path) -> None:
        p = tmp_path / "CLAUDE.md"
        p.write_text("@AGENTS.md\n", encoding="utf-8")
        assert check_claude_md_pointer_invariant(str(p)) is True

    def test_claude_md_pointer_extra_content(self, tmp_path: Path) -> None:
        p = tmp_path / "CLAUDE.md"
        p.write_text("@AGENTS.md\nstray content\n", encoding="utf-8")
        assert check_claude_md_pointer_invariant(str(p)) is False

    def test_claude_md_pointer_wrong_target(self, tmp_path: Path) -> None:
        p = tmp_path / "CLAUDE.md"
        p.write_text("@OTHER.md\n", encoding="utf-8")
        assert check_claude_md_pointer_invariant(str(p)) is False

    def test_claude_md_pointer_empty_file(self, tmp_path: Path) -> None:
        p = tmp_path / "CLAUDE.md"
        p.write_text("", encoding="utf-8")
        assert check_claude_md_pointer_invariant(str(p)) is False


class TestPointerInvariantFailureEmission:
    """The REGISTERED wrapper's own emission site, which the predicate tests above never reach.

    The tests above import only the pure helper, so validate_claude_md_pointer_invariant.py
    (`failed.append("CLAUDE.md pointer invariant")`) is executed by none of them and neutering it
    to `pass` survives them. These drive the wrapper itself with the check's root knob patched --
    _common is imported as a MODULE (see the check's imports), so the target is
    that module attribute and the helper's default relative path="CLAUDE.md" resolves against it.
    Every assertion is EXACT list equality on failed, never truthiness on the predicate.
    """

    @staticmethod
    def _run(root: Path) -> list[str]:
        failed: list[str] = []
        with (
            patch("scripts.checks.contracts.validate_claude_md_pointer_invariant._common.ROOT", root),
            patch("scripts.checks.contracts.validate_claude_md_pointer_invariant._tracked_entries", return_value=[]),
        ):
            validate_claude_md_pointer_invariant(failed)
        return failed

    def test_divergent_root_claude_md_appends_a_failure(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\nstray content\n", encoding="utf-8")
        assert self._run(tmp_path) == ["CLAUDE.md pointer invariant"]

    def test_missing_root_claude_md_appends_a_failure(self, tmp_path: Path) -> None:
        """No CLAUDE.md at all: the helper's OSError arm returns False and the wrapper must still
        append, not merely print."""
        assert self._run(tmp_path) == ["CLAUDE.md pointer invariant"]

    def test_clean_root_claude_md_appends_nothing(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        assert self._run(tmp_path) == []


class TestPointerInvariantAccountingDeclaration:
    """The wrapper declares the one file it examined, so a run is never recorded as undeclared."""

    @staticmethod
    def _declare(root: Path, content: str | None) -> registry._Declaration | None:
        if content is not None:
            (root / "CLAUDE.md").write_text(content, encoding="utf-8")
        registry.pop_declaration()
        with (
            patch("scripts.checks.contracts.validate_claude_md_pointer_invariant._common.ROOT", root),
            patch("scripts.checks.contracts.validate_claude_md_pointer_invariant._tracked_entries", return_value=[]),
        ):
            validate_claude_md_pointer_invariant([])
        return registry.pop_declaration()

    def test_clean_run_declares_one_examined_file(self, tmp_path: Path) -> None:
        declaration = self._declare(tmp_path, "@AGENTS.md\n")
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 1, "claude_md_files")

    def test_failing_run_still_declares_the_examined_file(self, tmp_path: Path) -> None:
        declaration = self._declare(tmp_path, "@AGENTS.md\nstray content\n")
        assert declaration is not None
        assert (declaration.kind, declaration.count, declaration.unit) == ("examined", 1, "claude_md_files")

    def test_missing_file_run_still_declares_the_examined_file(self, tmp_path: Path) -> None:
        declaration = self._declare(tmp_path, None)
        assert declaration is not None
        assert declaration.count == 1


def _files(files: dict[str, bytes | None]):
    def read(path: str) -> bytes:
        data = files[path]
        if data is None:
            raise OSError("denied")
        return data

    return read


def _entries(*paths: str, mode: str = "100644") -> list[tuple[str, str]]:
    return [(mode, p) for p in paths]


class TestFolderRulePairs:
    """Decision table of the folder CLAUDE.md / AGENTS.md pointer check, tracked-file list injected."""

    def test_claude_md_that_copies_its_agents_md_fails(self) -> None:
        read = _files({"a/CLAUDE.md": b"rules\n", "a/AGENTS.md": b"rules\n"})
        fails, pairs = check_folder_rule_pairs(_entries("a/CLAUDE.md", "a/AGENTS.md"), read)
        assert (fails, pairs) == (["a/CLAUDE.md is not exactly '@AGENTS.md\\n'"], 1)

    def test_pointer_beside_different_agents_md_passes(self) -> None:
        read = _files({"a/CLAUDE.md": b"@AGENTS.md\n", "a/AGENTS.md": b"other\n"})
        assert check_folder_rule_pairs(_entries("a/CLAUDE.md", "a/AGENTS.md"), read) == ([], 1)

    def test_differing_pair_fails(self) -> None:
        read = _files({"a/CLAUDE.md": b"one\n", "a/AGENTS.md": b"two\n"})
        fails, _ = check_folder_rule_pairs(_entries("a/CLAUDE.md", "a/AGENTS.md"), read)
        assert fails == ["a/CLAUDE.md is not exactly '@AGENTS.md\\n'"]

    def test_missing_agents_md_fails(self) -> None:
        fails, _ = check_folder_rule_pairs(_entries("a/CLAUDE.md"), _files({}))
        assert fails == ["a/CLAUDE.md has no sibling AGENTS.md"]

    def test_orphan_agents_md_fails(self) -> None:
        fails, _ = check_folder_rule_pairs(_entries("a/AGENTS.md"), _files({}))
        assert fails == ["a/AGENTS.md has no sibling CLAUDE.md"]

    def test_root_pair_is_not_examined_here(self) -> None:
        assert check_folder_rule_pairs(_entries("CLAUDE.md", "AGENTS.md"), _files({})) == ([], 0)

    def test_symlink_mode_fails_even_beside_a_pointer(self) -> None:
        entries = [("100644", "a/CLAUDE.md"), ("120000", "a/AGENTS.md")]
        read = _files({"a/CLAUDE.md": b"@AGENTS.md\n", "a/AGENTS.md": b"x"})
        fails, _ = check_folder_rule_pairs(entries, read)
        assert fails == ["a/AGENTS.md is not a regular file"]

    def test_submodule_mode_fails(self) -> None:
        entries = [("160000", "a/CLAUDE.md"), ("100644", "a/AGENTS.md")]
        fails, _ = check_folder_rule_pairs(entries, _files({}))
        assert fails == ["a/CLAUDE.md is not a regular file"]

    def test_unmatched_file_that_is_not_regular_reports_both(self) -> None:
        fails, _ = check_folder_rule_pairs([("120000", "a/AGENTS.md")], _files({}))
        assert fails == ["a/AGENTS.md has no sibling CLAUDE.md", "a/AGENTS.md is not a regular file"]

    def test_each_file_is_read_once(self) -> None:
        seen: list[str] = []

        def read(path: str) -> bytes:
            if path in seen:
                raise OSError(path)
            seen.append(path)
            return b"@AGENTS.md\n"

        assert check_folder_rule_pairs(_entries("a/CLAUDE.md", "a/AGENTS.md"), read) == ([], 1)

    def test_unreadable_file_fails(self) -> None:
        read = _files({"a/CLAUDE.md": b"x", "a/AGENTS.md": None})
        fails, _ = check_folder_rule_pairs(_entries("a/CLAUDE.md", "a/AGENTS.md"), read)
        assert fails == ["a/AGENTS.md is unreadable"]

    def test_non_ascii_directory_pair_is_decided_like_any_other(self) -> None:
        read = _files({"d\u00e9/CLAUDE.md": b"x", "d\u00e9/AGENTS.md": b"y"})
        fails, _ = check_folder_rule_pairs(_entries("d\u00e9/CLAUDE.md", "d\u00e9/AGENTS.md"), read)
        assert fails == ["d\u00e9/CLAUDE.md is not exactly '@AGENTS.md\\n'"]


class TestTrackedEntries:
    def _result(self, code: int, out: bytes = b"", err: bytes = b"") -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(["git"], code, out, err)

    def test_parses_nul_records_with_special_characters(self) -> None:
        out = b"100644 abc 0\ta b/CLAUDE.md\x00100755 def 0\tz/AGENTS.md\x00"
        with patch.object(_common, "run", return_value=self._result(0, out)):
            assert _tracked_entries() == [("100644", "a b/CLAUDE.md"), ("100755", "z/AGENTS.md")]

    def test_malformed_record_fails_closed(self) -> None:
        with patch.object(_common, "run", return_value=self._result(0, b"garbage\x00")):
            try:
                _tracked_entries()
            except RuntimeError as exc:
                assert "malformed" in str(exc)
            else:
                raise AssertionError("expected RuntimeError")

    def test_git_that_cannot_launch_fails_closed(self) -> None:
        with patch.object(_common, "run", side_effect=FileNotFoundError("git")):
            try:
                _tracked_entries()
            except RuntimeError as exc:
                assert "git could not run" in str(exc)
            else:
                raise AssertionError("expected RuntimeError")

    def test_query_failure_fails_closed(self) -> None:
        with patch.object(_common, "run", return_value=self._result(128, err=b"not a repo")):
            try:
                _tracked_entries()
            except RuntimeError as exc:
                assert "not a repo" in str(exc)
            else:
                raise AssertionError("expected RuntimeError")


class TestWrapperEmission:
    def _run(self, root: Path, entries: list[tuple[str, str]] | None) -> list[str]:
        failed: list[str] = []
        target = "scripts.checks.contracts.validate_claude_md_pointer_invariant"
        query = {"side_effect": RuntimeError("boom")} if entries is None else {"return_value": entries}
        with patch(f"{target}._common.ROOT", root), patch(f"{target}._tracked_entries", **query):
            validate_claude_md_pointer_invariant(failed)
        return failed

    def test_query_failure_appends_a_failure(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        assert self._run(tmp_path, None) == ["CLAUDE.md pointer invariant: tracked-file query failed: boom"]

    def test_differing_pair_appends_a_failure(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        (tmp_path / "a").mkdir()
        (tmp_path / "a/CLAUDE.md").write_text("one\n", encoding="utf-8")
        (tmp_path / "a/AGENTS.md").write_text("two\n", encoding="utf-8")
        failed = self._run(tmp_path, _entries("a/CLAUDE.md", "a/AGENTS.md"))
        assert failed == ["CLAUDE.md pointer invariant: a/CLAUDE.md is not exactly '@AGENTS.md\\n'"]

    def test_examined_count_is_the_root_file_plus_each_folder_pair(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        with patch.object(registry, "examined") as examined:
            self._run(tmp_path, _entries("a/CLAUDE.md", "a/AGENTS.md", "b/CLAUDE.md", "b/AGENTS.md"))
        examined.assert_called_once_with(3, unit="claude_md_files")


def test_every_tracked_claude_md_is_exact_pointer() -> None:
    """Live tree, independent of the check: each tracked CLAUDE.md is the pointer and has a tracked sibling AGENTS.md."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=_common.ROOT, capture_output=True, check=True).stdout
    tracked = {name.decode("utf-8") for name in listed.split(b"\0") if name}
    claude = {p for p in tracked if p.rsplit("/", 1)[-1] == "CLAUDE.md"}
    agents = {p for p in tracked if p.rsplit("/", 1)[-1] == "AGENTS.md"}
    assert {p for p in claude if (_common.ROOT / p).read_bytes() != b"@AGENTS.md\n"} == set()
    assert {p[: -len("CLAUDE.md")] for p in claude} == {p[: -len("AGENTS.md")] for p in agents}
    assert "CLAUDE.md" in claude and len(claude) >= 11
