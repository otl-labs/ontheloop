"""Unit tests for scripts/checks/deps/affected_channels.py -- the recall channels added
to the --pre affected-set derivation (extra-tree .py candidates, prose-mention data edges,
directory-reference edges for newly added files, and role references).

Derivation-level (end-to-end through derive_affected_tests) coverage of the same channels lives
in tests/checks/deps/affected_tests/test_recall_channels.py; this module tests the primitives.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from scripts.checks._source_roots import SourceRoot
from scripts.checks.deps import affected_channels as ac
from scripts.paths import current, role_rel
from tests.fixtures.declared_testpaths import declare_source_roots

SOURCE = (SourceRoot("scripts"), SourceRoot("src"))


@pytest.fixture(autouse=True)
def _declared_source_roots(tmp_path: Path) -> None:
    declare_source_roots(tmp_path)


class TestIsExtraTreePy:
    """A .py file outside src/|scripts/|tests/ is a data-edge candidate (it has mirror tests
    that quote its basename, but no import-graph node and no dedicated channel)."""

    def test_repo_edge_python_files_are_extra_tree(self) -> None:
        assert ac.is_extra_tree_py("setup.py", ("tests",), SOURCE)
        assert ac.is_extra_tree_py(".claude/hooks/edit_scope_guard.py", ("tests",), SOURCE)
        assert ac.is_extra_tree_py(".claude/statusline.py", ("tests",), SOURCE)

    def test_first_party_trees_are_not_extra_tree(self) -> None:
        assert not ac.is_extra_tree_py("scripts/validate.py", ("tests",), SOURCE)
        assert not ac.is_extra_tree_py("src/common/config.py", ("tests",), SOURCE)
        assert not ac.is_extra_tree_py("tests/test_validate.py", ("tests",), SOURCE)

    def test_non_python_is_not_extra_tree(self) -> None:
        assert not ac.is_extra_tree_py("docs/DECISIONS.md", ("tests",), SOURCE)
        assert not ac.is_extra_tree_py(".github/workflows/ci.yml", ("tests",), SOURCE)


class TestMentionPattern:
    """Word-boundary basename occurrence ANYWHERE in the text -- docstring, comment, prose --
    not only as a whole quoted string (the rec-2548 cluster's escape shape)."""

    def test_matches_bare_docstring_mention(self) -> None:
        pattern = ac.mention_pattern("source_registry.yaml")
        assert pattern.search('"""An independent raw-text scan of source_registry.yaml -- not yaml.safe_load."""')

    def test_matches_path_prefixed_mention(self) -> None:
        pattern = ac.mention_pattern("source_registry.yaml")
        assert pattern.search("# reads config/agent/data_quality/source_registry.yaml at import time")

    def test_matches_quoted_token_too(self) -> None:
        assert ac.mention_pattern("ci.yml").search('WORKFLOW = "ci.yml"')

    def test_does_not_match_inside_a_longer_basename(self) -> None:
        pattern = ac.mention_pattern("registry.yaml")
        assert not pattern.search("source_registry.yaml")
        assert not pattern.search("my.registry.yaml")

    def test_does_not_match_a_longer_trailing_identifier(self) -> None:
        assert not ac.mention_pattern("ci.yml").search("ci.yml-backup")


class TestDirectoryReferencePattern:
    """A file being added cannot be quoted anywhere yet and a file being deleted stops being
    there to quote, so the edge that matters is the one to tests that scan its CONTAINING
    DIRECTORY -- in both the plain-literal and the pathlib segment-join spelling."""

    def test_matches_plain_posix_directory_literal(self) -> None:
        assert ac.directory_reference_pattern(".github/workflows").search('WORKFLOWS = ROOT / ".github/workflows"')

    def test_matches_pathlib_segment_join_idiom(self) -> None:
        """The real escaping test (tests/ci_rca/taxonomy/test_load_and_classify.py) writes
        ROOT / ".github" / "workflows" -- a plain path literal never appears in its text."""
        assert ac.directory_reference_pattern(".github/workflows").search('oracle(ROOT / ".github" / "workflows")')

    def test_matches_glob_expression(self) -> None:
        assert ac.directory_reference_pattern("docs/contracts").search('sorted(glob("docs/contracts/*.yaml"))')

    def test_matches_trailing_slash_directory_literal(self) -> None:
        assert ac.directory_reference_pattern("docs/contracts").search('assert "docs/contracts/" not in text')

    def test_does_not_match_a_specific_file_reference(self) -> None:
        pattern = ac.directory_reference_pattern("docs/contracts")
        assert not pattern.search('CONTRACT = "docs/contracts/check-manifest.yaml"')

    def test_does_not_match_a_specific_file_in_segment_join_form(self) -> None:
        """The same specific-file read, spelled the pathlib way. Both guarantees are documented
        for BOTH forms, and a closing quote is not a terminator when a `/ "..."` segment follows."""
        pattern = ac.directory_reference_pattern("docs/contracts")
        assert not pattern.search('CONTRACT = ROOT / "docs" / "contracts" / "check-manifest.yaml"')
        assert not pattern.search('CONTRACT = ROOT / "docs/contracts" / "check-manifest.yaml"')

    def test_does_not_match_a_longer_sibling_directory(self) -> None:
        assert not ac.directory_reference_pattern("config/agent").search('"config/agentic/x.yaml"')

    def test_does_not_match_a_nested_sibling_in_segment_join_form(self) -> None:
        """`ROOT / "x" / "docs" / "contracts"` is x/docs/contracts -- a nested sibling, exactly
        what the plain-literal form already rejects via its leading path-boundary lookbehind."""
        assert not ac.directory_reference_pattern("docs/contracts").search('P = ROOT / "x" / "docs" / "contracts"')
        assert not ac.directory_reference_pattern("config").search('P = ROOT / "docs" / "config/*.yaml"')


class TestSingleSegmentRootRequiresPathContext:
    """A single-segment root (`config`) is also an ordinary Python identifier and an ordinary
    English word, so a bare occurrence carries no directory signal at all: measured, the bare
    form put 67 test modules -- git subcommand strings, `tmp_path / "config"` fixtures, prose --
    into the never-capped PROTECTED set for one added config/ file."""

    def test_glob_and_trailing_slash_forms_still_match(self) -> None:
        """The two forms every measured genuine config/ scanner is written in -- the structural
        size-governance class engine's `include:` globs, and a `config/` path-prefix test."""
        pattern = ac.directory_reference_pattern("config")
        assert pattern.search('    include: ["config/*.yaml", "config/*.yml"]')
        assert pattern.search('assert "config/" not in source')

    def test_bare_identifier_and_prose_forms_do_not_match(self) -> None:
        pattern = ac.directory_reference_pattern("config")
        assert not pattern.search("config = load_config()")
        assert not pattern.search('_git(["config", "user.email", "test@example.com"])')
        assert not pattern.search('"""The lock reads no config and exposes no escape hatch."""')

    def test_pathlib_fixture_directory_does_not_match(self) -> None:
        """`tmp_path / "config"` builds a synthetic fixture tree and observes nothing about the
        repo's config/ directory; it is indistinguishable from a genuine `ROOT / "config"` scan,
        and zero genuine repo-root scanners of config/ are written that way."""
        pattern = ac.directory_reference_pattern("config")
        assert not pattern.search('(tmp_path / "config").mkdir(parents=True)')
        assert not pattern.search('config_dir = tmp_path / "config"')

    def test_multi_segment_roots_keep_the_bare_directory_form(self) -> None:
        """Anti-vacuity: the path-context requirement is scoped to SINGLE-segment roots -- a
        multi-segment root is already unambiguous, so both of its spellings must still match."""
        assert ac.directory_reference_pattern(".github/workflows").search('oracle(ROOT / ".github" / "workflows")')
        assert ac.directory_reference_pattern("docs/contracts").search('D = ROOT / "docs/contracts"')


class TestNewFileReferenceDirs:
    """Only MEMBERSHIP-CHANGING (A / untracked / D) non-.py files under a curated root."""

    def test_added_file_under_curated_root_yields_its_parent_dir(self) -> None:
        assert ac.new_file_reference_dirs([("A", ".github/workflows/zzz.yml")]) == [".github/workflows"]

    def test_untracked_file_counts_as_added(self) -> None:
        assert ac.new_file_reference_dirs([("??", "docs/contracts/zzz-new.yaml")]) == ["docs/contracts"]

    def test_nested_dir_under_curated_root_yields_the_nested_dir(self) -> None:
        assert ac.new_file_reference_dirs([("A", "config/agent/data_quality/zzz.yaml")]) == ["config/agent/data_quality"]

    def test_deleted_file_under_curated_root_yields_its_parent_dir(self) -> None:
        """A retired file changes what a glob-scanning validator observes exactly as much as a
        new one does -- measured, `D .github/workflows/<x>.yml` selected 2 test modules against
        the 16 the same path's addition selected."""
        assert ac.new_file_reference_dirs([("D", ".github/workflows/retired.yml")]) == [".github/workflows"]
        assert ac.new_file_reference_dirs([("D", "docs/contracts/x.yaml")]) == ["docs/contracts"]

    def test_modified_files_are_excluded(self) -> None:
        """A modification leaves directory membership untouched, so a directory-counting test
        observes nothing new -- the precise path/basename channels own that edge."""
        assert ac.new_file_reference_dirs([("M", ".github/workflows/ci.yml")]) == []

    def test_added_or_deleted_python_file_is_excluded(self) -> None:
        """A .py path already has its own channels (mirror map, import closure, and -- for a
        deletion -- the structural dotted-module-token edge)."""
        assert ac.new_file_reference_dirs([("A", "config/agent/zzz.py")]) == []
        assert ac.new_file_reference_dirs([("D", "config/agent/zzz.py")]) == []

    def test_added_file_outside_curated_roots_is_excluded(self) -> None:
        assert ac.new_file_reference_dirs([("A", "docs/plans/PLAN-zzz.yaml"), ("A", "zzz.md")]) == []

    def test_curated_roots_are_the_evidence_backed_tuple(self) -> None:
        assert ac.GLOB_SCANNED_DIRS == (".github/workflows", "docs/contracts", "config")


class TestScanTestTexts:
    """One shared read of tests/**/*.py -- every text channel rides this single pass (test modules only)."""

    def test_yields_relpath_and_text_skipping_pycache(self, tmp_path: Path) -> None:
        (tmp_path / "tests" / "pkg").mkdir(parents=True)
        (tmp_path / "tests" / "pkg" / "test_a.py").write_text("body\n", encoding="utf-8")
        (tmp_path / "tests" / "__pycache__").mkdir()
        (tmp_path / "tests" / "__pycache__" / "test_b.py").write_text("cached\n", encoding="utf-8")
        assert list(ac.scan_test_texts(tmp_path, ("tests",))) == [("tests/pkg/test_a.py", "body\n")]

    def test_missing_tests_dir_yields_nothing(self, tmp_path: Path) -> None:
        assert list(ac.scan_test_texts(tmp_path, ("tests",))) == []

    def test_unreadable_entry_is_skipped_without_losing_its_siblings(self, tmp_path: Path) -> None:
        """A .py-suffixed directory is what rglob hands back for a stray build artifact; reading
        it raises OSError, and one such entry must not take the whole channel down."""
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_artifact.py").mkdir()
        (tmp_path / "tests" / "test_a.py").write_text("body\n", encoding="utf-8")
        assert list(ac.scan_test_texts(tmp_path, ("tests",))) == [("tests/test_a.py", "body\n")]

    def test_only_test_modules_are_scanned(self, tmp_path: Path) -> None:
        pkg = tmp_path / "tests" / "pkg"
        pkg.mkdir(parents=True)
        for name in ("test_a.py", "conformance_suite.py", "helper.py", "conftest.py"):
            (pkg / name).write_text("x\n", encoding="utf-8")
        assert [rel for rel, _ in ac.scan_test_texts(tmp_path, ("tests",))] == ["tests/pkg/test_a.py"]

    def test_test_module_glob_matches_pyproject_python_files(self) -> None:
        import tomllib

        root = Path(__file__).resolve().parents[3]
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        assert [ac.TEST_MODULE_GLOB] == data["tool"]["pytest"]["ini_options"]["python_files"]


class TestScanReferenceChannels:
    """The three text channels are disjoint by construction: a precise hit is never re-reported
    as a mention hit (precision wins), and the directory channel is independent of both."""

    def _repo(self, tmp_path: Path, **files: str) -> Path:
        (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (tmp_path / "tests" / f"{name}.py").write_text(text, encoding="utf-8")
        return tmp_path

    def test_precise_hit_wins_over_mention_hit(self, tmp_path: Path) -> None:
        self._repo(tmp_path, test_quoted='CFG = "thing.yaml"\n', test_prose='"""reads thing.yaml here."""\n')
        precise, mention, dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=["config/thing.yaml"],
            quoted_patterns=[re.compile(r"['\"]([^'\"]*/)?thing\.yaml['\"]")],
            mention_basenames=["thing.yaml"],
            directory_paths=[],
        )
        assert precise == {"tests/test_quoted.py"}
        assert mention == {"tests/test_prose.py"}
        assert dirref == set()

    def test_directory_channel_is_independent(self, tmp_path: Path) -> None:
        self._repo(tmp_path, test_dir_scanner='D = ROOT / ".github/workflows"\n')
        precise, mention, dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=[],
            quoted_patterns=[],
            mention_basenames=[],
            directory_paths=[".github/workflows"],
        )
        assert (precise, mention) == (set(), set())
        assert dirref == {"tests/test_dir_scanner.py"}

    def test_quoted_needles_match_the_unfiltered_scan(self, tmp_path: Path) -> None:
        self._repo(tmp_path, test_quoted='CFG = "docs/thing.yaml"\n', test_other='CFG = "other.yaml"\n')
        patterns = [re.compile(r"['\"]([^'\"]*/)?thing\.yaml['\"]"), re.compile(r"['\"]([^'\"]*/)?gone\.yaml['\"]")]
        kwargs = {"path_literals": [], "mention_basenames": [], "directory_paths": []}
        plain = ac.scan_reference_channels(tmp_path, ("tests",), quoted_patterns=patterns, **kwargs)
        filtered = ac.scan_reference_channels(
            tmp_path, ("tests",), quoted_patterns=patterns, quoted_needles=["thing.yaml", "gone.yaml"], **kwargs
        )
        assert filtered == plain
        assert filtered[0] == {"tests/test_quoted.py"}

    def test_quoted_pattern_is_not_run_when_its_needle_is_absent(self, tmp_path: Path) -> None:
        class Exploding:
            def search(self, _text: str) -> None:
                raise AssertionError("regex ran without its needle in the text")

        self._repo(tmp_path, test_quoted='CFG = "unrelated.yaml"\n')
        precise, _mention, _dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=[],
            quoted_patterns=[Exploding()],  # type: ignore[list-item]
            quoted_needles=["thing.yaml"],
            mention_basenames=[],
            directory_paths=[],
        )
        assert precise == set()

    def test_segment_pattern_is_not_run_unless_its_basename_is_a_quoted_segment(self, tmp_path: Path) -> None:
        searched: list[str] = []

        class Recording:
            def search(self, text: str) -> None:
                searched.append(text)

        self._repo(tmp_path, test_prose='"""reads thing.yaml here."""\n', test_quoted='CFG = "docs/thing.yaml"\n')
        precise, _mention, _dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=[],
            quoted_patterns=[],
            segment_patterns=[("thing.yaml", Recording())],  # type: ignore[list-item]
            mention_basenames=[],
            directory_paths=[],
        )
        assert precise == set()
        assert searched == ['CFG = "docs/thing.yaml"\n']

    def test_mention_regex_is_not_built_for_a_token_basename(self, tmp_path: Path, monkeypatch) -> None:
        def explode(_basename: str) -> None:
            raise AssertionError("mention_pattern built for a token basename")

        monkeypatch.setattr(ac, "mention_pattern", explode)
        self._repo(tmp_path, test_prose='"""reads thing.yaml here."""\n', test_other='"""nothing."""\n')
        _precise, mention, _dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=[],
            quoted_patterns=[],
            mention_basenames=["thing.yaml"],
            directory_paths=[],
        )
        assert mention == {"tests/test_prose.py"}

    def test_path_literals_are_checked_only_under_a_present_parent(self, tmp_path: Path, monkeypatch) -> None:
        checked: list[str] = []

        class Counting(str):
            __slots__ = ()

            def __contains__(self, item: object) -> bool:
                checked.append(str(item))
                return super().__contains__(item)

        monkeypatch.setattr(ac, "scan_test_texts", lambda *_a: iter([("tests/test_a.py", Counting("nothing here\n"))]))
        literals = [f"config/registry/entries/shard-{n}.yaml" for n in range(50)]
        precise, mention, dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=literals,
            quoted_patterns=[],
            mention_basenames=[],
            directory_paths=[],
        )
        assert (precise, mention, dirref) == (set(), set(), set())
        assert checked == ["config/registry/entries/"]

    def test_lookups_match_the_regex_scan(self, tmp_path: Path) -> None:
        texts = {
            "test_trailing": '"""see registry.yaml."""\n',
            "test_longer": '"""see source_registry.yaml and ci.yml-backup"""\n',
            "test_bak": 'x = "registry.yaml.bak"\n',
            "test_quoted_path": "x = 'config/registry.yaml'\n",
            "test_mixed": "x = \"registry.yaml'\n",
            "test_unicode": '"""\u00e9registry.yaml"""\n',
            "test_space": 'x = "my file.yaml"\n',
            "test_quote": 'x = "we\'ird.yaml"\n',
            "test_literal": 'x = "config/registry.yaml"\n',
        }
        self._repo(tmp_path, **texts)
        names = ["registry.yaml", "ci.yml", "my file.yaml", "we'ird.yaml"]
        paths = [f"config/{n}" for n in names]
        quoted = {n: re.compile(r"['\"]([^'\"]*/)?" + re.escape(n) + r"['\"]") for n in names}
        expected_precise, expected_mention = set(), set()
        for rel, text in ac.scan_test_texts(tmp_path, ("tests",)):
            if any(p in text for p in paths) or any(q.search(text) for q in quoted.values()):
                expected_precise.add(rel)
            elif any(ac.mention_pattern(n).search(text) for n in names):
                expected_mention.add(rel)
        plain = [n for n in names if "'" not in n]
        precise, mention, _dirref = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=paths,
            quoted_patterns=[quoted["we'ird.yaml"]],
            quoted_needles=["we'ird.yaml"],
            segment_patterns=[(n, quoted[n]) for n in plain],
            mention_basenames=names,
            directory_paths=[],
        )
        assert (precise, mention) == (expected_precise, expected_mention)
        assert expected_precise and expected_mention


def test_distribution_dirs_name_the_folder_that_builds_a_nested_root(tmp_path: Path) -> None:
    source = (*SOURCE, SourceRoot("packages/x/src/pkg"))
    assert ac.distribution_dirs(tmp_path, source) == ()
    (tmp_path / "packages/x/src").mkdir(parents=True)
    (tmp_path / "packages/x/pyproject.toml").write_text("", encoding="utf-8")
    built = ac.distribution_dirs(tmp_path, source)
    assert built == ("packages/x",)
    assert ac.new_file_reference_dirs([("M", "packages/x/LICENSE"), ("M", "packages/xy/LICENSE")], built) == ["packages/x"]


class TestRoleReferences:
    """A test that reads a file by its path role holds no file name, so only the role call can select it (rec-7152)."""

    def test_a_changed_file_is_named_by_its_role(self) -> None:
        assert ac.roles_naming([role_rel("arrival_declarations"), "config/ci_rca/taxonomy.yaml", "docs/none.md"]) == {
            "arrival_declarations",
            "ci_rca_taxonomy",
        }
        assert ac.roles_naming([]) == frozenset()

    def test_a_folder_role_names_no_file(self) -> None:
        folder = role_rel("plans")
        assert folder.endswith("/")
        assert ac.roles_naming([folder, folder.rstrip("/"), folder + "PLAN-x.yaml"]) == frozenset()

    def test_a_role_outside_the_project_is_left_out(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        project = tmp_path / "project"
        active = dataclasses.replace(current(), project_root=project, instance_root=project / "ontheloop")
        monkeypatch.setattr(ac, "current", lambda: active)
        assert ac.roles_naming(["config/ci_rca/taxonomy.yaml", "docs/DECISIONS.md"]) == {"decisions"}

    @pytest.mark.parametrize(
        ("line", "hit"),
        [
            ('x = role("some_role")', True),
            ("x = role_rel('some_role')", True),
            ('x = paths.role(\n    "some_role",\n    active)', True),
            ('x = _role_rel("some_role")', True),
            ('x = role("some_role_more")', False),
            ('x = role_row("some_role")', False),
            ('x = vendored_role("some_role")', False),
            ('x = role(name)\ny = "some_role"', False),
        ],
    )
    def test_only_a_call_that_names_the_role_is_a_precise_hit(self, tmp_path: Path, line: str, hit: bool) -> None:
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests/test_a.py").write_text(line + "\n", encoding="utf-8")
        found = ac.scan_reference_channels(
            tmp_path,
            ("tests",),
            path_literals=[],
            quoted_patterns=[],
            mention_basenames=[],
            directory_paths=[],
            role_names=frozenset({"some_role"}),
        )
        assert found == ({"tests/test_a.py"} if hit else set(), set(), set())


class TestRunByPathHits:
    """A test that starts a changed .py file by its path, or loads a hook by its module name, is found by its text."""

    TOOL, HOOK = "scripts/ci/tool.py", ".claude/hooks/gate_hook.py"

    def _hits(self, tmp_path: Path, status: str, changed: str, text: str) -> set[str]:
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests/test_x.py").write_text(text + "\n", encoding="utf-8")
        return ac.run_by_path_hits(tmp_path, ("tests",), [(status, changed)], SOURCE)

    @pytest.mark.parametrize(
        ("changed", "text"),
        [
            (TOOL, 'P = "/app/scripts/ci/tool.py"'),
            (TOOL, 'P = ROOT / "ci" / "tool.py"'),
            (HOOK, 'P = ".claude/hooks/gate_hook.py"'),
            (HOOK, "    from gate_hook import main"),
            (HOOK, "NAME = 'gate_hook'"),
            (HOOK, "import os, gate_hook"),
            (HOOK, "import os; import gate_hook"),
            (HOOK, "from hooks import gate_hook"),
        ],
    )
    def test_each_form_is_a_hit(self, tmp_path: Path, changed: str, text: str) -> None:
        assert self._hits(tmp_path, "M", changed, text) == {"tests/test_x.py"}

    @pytest.mark.parametrize(
        ("status", "changed", "text"),
        [
            ("M", TOOL, 'P = "tool.py"'),
            ("M", TOOL, 'P = ROOT / "ci" / "my_tool.py"'),
            ("M", HOOK, "import gate_hooks"),
            ("D", TOOL, 'P = "scripts/ci/tool.py"'),
            ("M", "scripts/ci/__init__.py", 'P = "scripts/ci/__init__.py"'),
            ("M", "tests/helper.py", 'P = "tests/helper.py"'),
            ("M", "scripts/ci/tool.sh", 'P = "scripts/ci/tool.sh"'),
        ],
    )
    def test_what_is_not_covered_is_no_hit(self, tmp_path: Path, status: str, changed: str, text: str) -> None:
        assert self._hits(tmp_path, status, changed, text) == set()


class TestFilesNamingDeleted:
    """A source file that holds a deleted module's name in a string is named; one that only mentions it in prose is not."""

    GONE = ("D", "scripts/ci/old_check.py")

    def _naming(self, tmp_path: Path, files: dict[str, str], *entries: tuple[str, str]) -> list[str]:
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + "\n", encoding="utf-8")
        return ac.files_naming_deleted(tmp_path, entries or (self.GONE,), ("tests",), SOURCE)

    def test_only_the_files_that_hold_the_name_in_a_string_are_named(self, tmp_path: Path) -> None:
        files = {
            "scripts/a.py": 'RULE = "gate:old_check"',
            "scripts/b.py": '"""old_check ran here."""',
            "scripts/c.py": 'RULE = "my_old_check"',
            "scripts/d.py": 'RULE = ("old_check"',
            "scripts/__pycache__/e.py": 'RULE = "old_check"',
        }
        assert self._naming(tmp_path, files) == ["scripts/a.py"]

    def test_a_one_word_name_and_a_changed_file_name_nothing(self, tmp_path: Path) -> None:
        files = {"scripts/a.py": 'RULES = ("report", "old_check")'}
        assert self._naming(tmp_path, files, ("D", "scripts/ci/report.py"), ("M", self.GONE[1])) == []

    def test_no_source_file_is_looked_for_when_no_name_is_left(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(*_: object) -> None:
            raise AssertionError("the source tree was walked")

        monkeypatch.setattr(Path, "rglob", refuse)
        assert ac.files_naming_deleted(tmp_path, [("D", "scripts/ci/report.py")], ("tests",), SOURCE) == []

    def test_a_name_that_another_module_still_has_names_nothing(self, tmp_path: Path) -> None:
        files = {"scripts/a.py": 'RULE = "old_check"', "scripts/new/old_check.py": "X = 1"}
        assert self._naming(tmp_path, files) == []
