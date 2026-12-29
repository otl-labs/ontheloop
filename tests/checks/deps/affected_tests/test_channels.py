"""Per-channel selection tests for scripts/checks/deps/affected_tests.py (Decision
affected-set-selection). Every class below exercises the REAL selector (derive_affected_tests)
against a small, self-contained fixture repo under tmp_path -- never a mock of the selector
itself. Split from tests/checks/deps/test_affected_tests.py (Decision 128 SLOC decomposition,
concern-split: per-channel derivation vs. tests/checks/deps/affected_tests/test_derivation.py's
aggregation/cap/manifest/invariant tests).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks._source_roots import SourceRoot
from scripts.checks.deps import affected_graph
from scripts.checks.deps import affected_tests as at
from tests.fixtures.affected_tests_helpers import write_file as _write
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths


@pytest.fixture(autouse=True)
def _declared_source_roots(tmp_path: Path) -> None:
    declare_source_roots(tmp_path)


@pytest.fixture(autouse=True)
def _declared_testpaths(tmp_path: Path) -> None:
    declare_testpaths(tmp_path, "tests")


class TestImportClosureChannel:
    """A source-only diff (no test file edited) selects its reverse-dependency test modules."""

    def test_source_only_change_selects_reverse_dep_test(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/foo.py", "def bar():\n    pass\n")
        _write(
            tmp_path,
            "tests/test_foo_consumer.py",
            "from scripts.foo import bar\n\ndef test_bar():\n    bar()\n",
        )
        result = at.derive_affected_tests([("M", "scripts/foo.py")], repo_root=tmp_path)
        assert "tests/test_foo_consumer.py" in result["selected"]
        assert result["manifest"]["edited_set"] == [], "no test file was literally changed"
        assert result["manifest"]["provenance"]["tests/test_foo_consumer.py"] == "import_closure_direct"

    def test_unrelated_test_not_selected(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/foo.py", "def bar():\n    pass\n")
        _write(tmp_path, "tests/test_foo_consumer.py", "from scripts.foo import bar\n\ndef test_bar():\n    bar()\n")
        _write(tmp_path, "tests/test_unrelated.py", "def test_x():\n    assert True\n")
        result = at.derive_affected_tests([("M", "scripts/foo.py")], repo_root=tmp_path)
        assert "tests/test_unrelated.py" not in result["selected"]


class TestDataEdgeChannel:
    """Incident A: a YAML entry-count change selects the test that reads it; the channel has
    teeth (disabling it drops the selection)."""

    def _fixture(self, tmp_path: Path) -> None:
        _write(tmp_path, "docs/ROADMAP-PLATFORM.yaml", "tier_items: []\n")
        _write(
            tmp_path,
            "tests/test_roadmap_reader.py",
            'ROADMAP = "ROADMAP-PLATFORM.yaml"\n\ndef test_reads_roadmap():\n    assert ROADMAP\n',
        )

    def test_yaml_change_selects_reading_test(self, tmp_path: Path) -> None:
        self._fixture(tmp_path)
        result = at.derive_affected_tests([("M", "docs/ROADMAP-PLATFORM.yaml")], repo_root=tmp_path)
        assert "tests/test_roadmap_reader.py" in result["selected"]
        assert result["manifest"]["provenance"]["tests/test_roadmap_reader.py"] == "data_edge"

    def test_disabling_channel_drops_selection(self, tmp_path: Path) -> None:
        self._fixture(tmp_path)
        with patch("scripts.checks.deps.affected_tests._data_edge_channel", return_value=set()):
            result = at.derive_affected_tests([("M", "docs/ROADMAP-PLATFORM.yaml")], repo_root=tmp_path)
        assert "tests/test_roadmap_reader.py" not in result["selected"]

    def test_explicit_suite_referencing_a_changed_file_is_not_selected(self, tmp_path: Path) -> None:
        quote = 'CFG = "docs/contracts/project-configuration.yaml"\n\ndef test_x():\n    assert CFG\n'
        _write(tmp_path, "docs/contracts/project-configuration.yaml", "a: 1\n")
        _write(tmp_path, "tests/persona_hosts/conformance_suite.py", quote)
        _write(tmp_path, "tests/persona_hosts/test_pin.py", quote)
        result = at.derive_affected_tests([("M", "docs/contracts/project-configuration.yaml")], repo_root=tmp_path)
        assert "tests/persona_hosts/test_pin.py" in result["selected"]
        assert "tests/persona_hosts/conformance_suite.py" not in result["selected"]
        assert "tests/persona_hosts/conformance_suite.py" not in result["manifest"]["provenance"]

    def test_data_edge_channel_routes_basenames_to_segments(self, tmp_path: Path) -> None:
        entries = [
            ("A", "docs/thing.yaml"),
            ("D", "scripts/doomed.py"),
            ("M", "config/other.yaml"),
            ("A", "config/we'ird.yaml"),
        ]
        seen: dict[str, list] = {}

        def fake_scan(_root: Path, _roots: tuple[str, ...], **kwargs: list) -> tuple[set[str], set[str], set[str]]:
            seen.update(kwargs)
            return set(), set(), set()

        with patch.object(at, "scan_reference_channels", fake_scan):
            at._data_edge_channel(entries, tmp_path, ("tests",), (SourceRoot("scripts"), SourceRoot("src")))
        segments = seen["segment_patterns"]
        assert [basename for basename, _pattern in segments] == ["thing.yaml", "doomed.py", "other.yaml"]
        for basename, pattern in segments:
            assert pattern.search(f'"{basename}"')
            assert pattern.search(f'"some/dir/{basename}"')
        assert seen["quoted_needles"] == ["we'ird.yaml", "scripts.doomed"]
        assert len(seen["quoted_patterns"]) == len(seen["quoted_needles"]) == 2
        assert seen["quoted_patterns"][1].search("import scripts.doomed")


class TestRunByPath:
    """A script a test starts by its path, and a hook it names by module name, select that test by its text."""

    @pytest.mark.parametrize(
        ("changed", "line"),
        [
            ("scripts/ci/overlay.py", 'SCRIPT = ROOT / "scripts" / "ci" / "overlay.py"'),
            ("scripts/ci/overlay.py", 'SCRIPT = ROOT / "scripts/ci/overlay.py"'),
            (".claude/hooks/gate_hook.py", "import gate_hook as gh"),
            (".claude/hooks/gate_hook.py", 'HOOK = "gate_hook"'),
        ],
    )
    def test_the_test_that_starts_the_file_is_selected(self, tmp_path: Path, changed: str, line: str) -> None:
        _write(tmp_path, changed, "def run():\n    pass\n")
        _write(tmp_path, "tests/test_runs_it.py", f"{line}\n\ndef test_x():\n    pass\n")
        _write(
            tmp_path,
            "tests/test_other.py",
            "import gate_hooks\n\nNAMES = ('my_overlay.py', 'overlay.py')\n\ndef test_x():\n    pass\n",
        )
        result = at.derive_affected_tests([("M", changed)], repo_root=tmp_path)
        assert result["selected"] == ["tests/test_runs_it.py"]
        assert result["manifest"]["provenance"]["tests/test_runs_it.py"] == "run_by_path"

    def test_a_persona_script_edit_selects_the_test_that_runs_it(self) -> None:
        result = at.derive_affected_tests([("M", "scripts/run_persona.py")])
        assert result["manifest"]["provenance"]["tests/persona_hosts/test_fixture_persona_run.py"] == "run_by_path"

    @pytest.mark.parametrize("cap", [0, 1, 2, at.CAP])
    def test_its_hits_never_drop_a_test_the_cap_would_keep(self, tmp_path: Path, cap: int) -> None:
        """At cap=1 only _residue_keep_set's floor keeps test_aaa: a hit counted as protected would defer it."""
        _write(tmp_path, "scripts/base.py", "X = 1\n")
        _write(tmp_path, "scripts/near.py", "from scripts.base import X\n")
        _write(tmp_path, "scripts/mid.py", "from scripts.near import X\n")
        _write(tmp_path, "scripts/far.py", "from scripts.mid import X\n")
        starts = 'P = "scripts/base.py"\n'
        bodies = {
            "zzz": "import scripts.near\n",
            "aaa": "import scripts.far\n",
            "bbb": "import scripts.far\n" + starts,
            "run": starts,
        }
        for name, body in bodies.items():
            _write(tmp_path, f"tests/test_{name}.py", f"{body}\ndef test_x():\n    pass\n")
        diff = [("M", "scripts/base.py")]
        with patch.object(at, "run_by_path_hits", return_value=set()):
            before = set(at.derive_affected_tests(diff, repo_root=tmp_path, cap=cap)["selected"])
        after = at.derive_affected_tests(diff, repo_root=tmp_path, cap=cap)
        hits = {"tests/test_bbb.py", "tests/test_run.py"}
        assert set(after["selected"]) == before | hits
        assert not hits & set(after["manifest"]["deferred"])
        assert after["manifest"]["channels"]["run_by_path"] == 2
        if cap == 1:
            assert before == {"tests/test_zzz.py", "tests/test_aaa.py"}


class TestDeletedPathDataEdge:
    """Incident B: a deleted test file's bytes are referenced (by basename) from a surviving
    meta-test -- made visible by the status-aware diff's D-status entries."""

    def test_deleted_file_selects_meta_test_reading_its_bytes(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "tests/test_meta_reader.py",
            'TARGET = "test_deleted_thing.py"\n\ndef test_reads_target():\n    assert TARGET\n',
        )
        result = at.derive_affected_tests([("D", "tests/test_deleted_thing.py")], repo_root=tmp_path)
        assert "tests/test_meta_reader.py" in result["selected"]
        assert "tests/test_deleted_thing.py" not in result["selected"], "a deleted file cannot be selected to run"
        assert result["manifest"]["provenance"]["tests/test_meta_reader.py"] == "data_edge"


class TestFacadeNodeSoundness:
    """A facade-only (__init__.py re-export, Decision 124) import selects its dependents."""

    def test_facade_change_selects_package_importer(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/pkg/__init__.py", "from scripts.pkg.impl import helper\n")
        _write(tmp_path, "scripts/pkg/impl.py", "def helper():\n    pass\n")
        _write(
            tmp_path,
            "tests/test_pkg_consumer.py",
            "from scripts.pkg import helper\n\ndef test_helper():\n    helper()\n",
        )
        result = at.derive_affected_tests([("M", "scripts/pkg/__init__.py")], repo_root=tmp_path)
        assert "tests/test_pkg_consumer.py" in result["selected"]


class TestPatchStringEdgeSoundness:
    """A patch("scripts.x.y")-string-only dependency selects the target module's tests."""

    def test_patch_string_only_reference_selects_test(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/target.py", "def run():\n    pass\n")
        _write(
            tmp_path,
            "tests/test_patches_target.py",
            'from unittest.mock import patch\n\ndef test_x():\n    with patch("scripts.target.run"):\n        pass\n',
        )
        result = at.derive_affected_tests([("M", "scripts/target.py")], repo_root=tmp_path)
        assert "tests/test_patches_target.py" in result["selected"]
        assert result["manifest"]["provenance"]["tests/test_patches_target.py"] == "import_closure_direct"


class TestDataEdgePrecision:
    """A common-basename change (config.py, utils.py, __init__.py) does NOT over-select every
    test that merely mentions that word via a bare substring -- only precise path/quoted-token
    references select."""

    def test_bare_substring_mention_not_selected(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "tests/test_bare_mention.py",
            "# see myconfig.py_backup or someconfig.py for details\n\ndef test_x():\n    assert True\n",
        )
        _write(
            tmp_path,
            "tests/test_precise_reference.py",
            'CONFIG_PATH = "config.py"\n\ndef test_y():\n    assert CONFIG_PATH\n',
        )
        result = at.derive_affected_tests([("D", "scripts/config.py")], repo_root=tmp_path)
        assert "tests/test_precise_reference.py" in result["selected"]
        assert "tests/test_bare_mention.py" not in result["selected"]

    def test_common_basename_deleted_init_does_not_blow_up_selection(self, tmp_path: Path) -> None:
        for i in range(5):
            _write(tmp_path, f"tests/test_unrelated_{i}.py", "def test_x():\n    assert True\n")
        result = at.derive_affected_tests([("D", "scripts/pkg/__init__.py")], repo_root=tmp_path)
        assert result["selected"] == []


class TestMirrorMapChannel:
    """channel 3: scripts.test_coverage_checker.map_source_to_test() mirror map (read-only)."""

    def test_mirror_map_hit_selects_mapped_test(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/checks/hygiene/validate_something.py", "def validate_something(failed):\n    pass\n")
        _write(tmp_path, "tests/checks/hygiene/test_validate_something.py", "def test_x():\n    assert True\n")
        with patch("scripts.test_coverage_checker.ROOT", tmp_path):
            result = at.derive_affected_tests([("M", "scripts/checks/hygiene/validate_something.py")], repo_root=tmp_path)
        assert "tests/checks/hygiene/test_validate_something.py" in result["selected"]


class TestMirrorMapChannelDirectory:
    """A concern-split mirror package contributes file-grained affected-set entries."""

    def test_directory_mirror_target_expands_to_test_modules(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/ops_data_portal.py", "def write():\n    pass\n")
        _write(tmp_path, "tests/ops_data_portal/test_write.py", "def test_write():\n    assert True\n")
        _write(tmp_path, "tests/ops_data_portal/nested/test_retry.py", "def test_retry():\n    assert True\n")
        _write(tmp_path, "tests/ops_data_portal/helper.py", "VALUE = 1\n")
        _write(tmp_path, "tests/ops_data_portal/__pycache__/test_cached.py", "garbage\n")
        with patch("scripts.test_coverage_checker.ROOT", tmp_path):
            result = at.derive_affected_tests([("M", "scripts/ops_data_portal.py")], repo_root=tmp_path)
        assert "tests/ops_data_portal/test_write.py" in result["selected"]
        assert "tests/ops_data_portal/nested/test_retry.py" in result["selected"]
        assert "tests/ops_data_portal" not in result["selected"]
        assert "tests/ops_data_portal/helper.py" not in result["selected"]
        assert not any("__pycache__" in path for path in result["selected"])


class TestConftestSubtreeChannel:
    """channel 4: a changed tests/**/conftest.py selects every test_*.py under it."""

    def test_conftest_change_selects_subtree_tests(self, tmp_path: Path) -> None:
        _write(tmp_path, "tests/pkg/conftest.py", "")
        _write(tmp_path, "tests/pkg/test_a.py", "def test_a():\n    assert True\n")
        _write(tmp_path, "tests/pkg/sub/test_b.py", "def test_b():\n    assert True\n")
        _write(tmp_path, "tests/other/test_c.py", "def test_c():\n    assert True\n")
        result = at.derive_affected_tests([("M", "tests/pkg/conftest.py")], repo_root=tmp_path)
        assert "tests/pkg/test_a.py" in result["selected"]
        assert "tests/pkg/sub/test_b.py" in result["selected"]
        assert "tests/other/test_c.py" not in result["selected"]


class TestConftestSubtreeChannelEdgeCases:
    """Direct coverage of _conftest_subtree_channel's defensive branches."""

    def test_conftest_outside_tests_dir_ignored(self, tmp_path: Path) -> None:
        _write(tmp_path, "conftest.py", "")
        _write(tmp_path, "tests/test_unrelated.py", "def test_x():\n    assert True\n")
        result = at.derive_affected_tests([("M", "conftest.py")], repo_root=tmp_path)
        assert result["selected"] == []

    def test_conftest_dir_missing_on_disk_is_skipped(self, tmp_path: Path) -> None:
        result = at.derive_affected_tests([("M", "tests/ghost_subdir/conftest.py")], repo_root=tmp_path)
        assert result["selected"] == []


class TestModuleToTestPathHelper:
    """Direct coverage of _module_to_test_path's branches (regex-matches-but-file-absent).

    The helper moved to scripts/checks/deps/affected_graph.py with the rest of the graph
    channels; affected_tests.py never calls it directly, so it is NOT re-imported there and
    these call sites address the owning module.
    """

    def test_regex_matches_but_file_does_not_exist_returns_none(self, tmp_path: Path) -> None:
        assert affected_graph._module_to_test_path("tests.foo.test_ghost", tmp_path, ("tests",)) is None

    def test_non_test_shaped_module_returns_none(self, tmp_path: Path) -> None:
        assert affected_graph._module_to_test_path("tests.pkg", tmp_path, ("tests",)) is None


class TestImportClosureChannelDirect:
    """Direct coverage: a changed source file whose module maps to no live graph node
    (e.g. it does not actually exist on disk) is skipped, not an error."""

    def test_nonexistent_changed_file_contributes_nothing(self, tmp_path: Path) -> None:
        _write(tmp_path, "scripts/placeholder.py", "x = 1\n")
        direct, transitive, distance = at._import_closure_channel(["scripts/does_not_exist.py"], tmp_path, ("tests",))
        assert direct == set()
        assert transitive == set()
        assert distance == {}

    def test_distance_is_the_fewest_import_hops_to_a_changed_module(self, tmp_path: Path) -> None:
        """The residue's relevance rank: a direct importer is 1 hop, its own importer is 2."""
        _write(tmp_path, "scripts/base.py", "def do():\n    pass\n")
        _write(tmp_path, "scripts/mid.py", "from scripts.base import do\n\ndef mid():\n    do()\n")
        _write(tmp_path, "tests/test_direct.py", "from scripts.base import do\n\ndef test_d():\n    do()\n")
        _write(tmp_path, "tests/test_indirect.py", "from scripts.mid import mid\n\ndef test_i():\n    mid()\n")

        direct, transitive, distance = at._import_closure_channel(["scripts/base.py"], tmp_path, ("tests",))

        assert direct == {"tests/test_direct.py"}
        assert transitive == {"tests/test_indirect.py"}
        assert distance == {"tests/test_direct.py": 1, "tests/test_indirect.py": 2}


class TestDataEdgeChannelEdgeCases:
    """Direct/derivation coverage of _data_edge_channel's defensive branches."""

    def test_no_tests_dir_returns_empty(self, tmp_path: Path) -> None:
        result = at.derive_affected_tests([("M", "docs/some.yaml")], repo_root=tmp_path)
        assert result["selected"] == []

    def test_pycache_entries_skipped(self, tmp_path: Path) -> None:
        _write(tmp_path, "docs/some.yaml", "a: 1\n")
        _write(tmp_path, "tests/test_reader.py", 'REF = "some.yaml"\n\ndef test_x():\n    assert REF\n')
        pycache_file = tmp_path / "tests" / "__pycache__" / "test_cached.py"
        pycache_file.parent.mkdir(parents=True, exist_ok=True)
        pycache_file.write_text("garbage bytecode stand-in referencing some.yaml", encoding="utf-8")
        result = at.derive_affected_tests([("M", "docs/some.yaml")], repo_root=tmp_path)
        assert "tests/test_reader.py" in result["selected"]
        assert not any("__pycache__" in p for p in result["selected"])

    def test_unreadable_test_file_is_skipped_not_fatal(self, tmp_path: Path) -> None:
        """A path matching *.py that is actually a directory (not a file) raises OSError on
        read_text() -- must be skipped gracefully, not crash the whole scan."""
        _write(tmp_path, "docs/some.yaml", "a: 1\n")
        _write(tmp_path, "tests/test_reader.py", 'REF = "some.yaml"\n\ndef test_x():\n    assert REF\n')
        (tmp_path / "tests" / "test_weird_dir.py").mkdir(parents=True)
        result = at.derive_affected_tests([("M", "docs/some.yaml")], repo_root=tmp_path)
        assert "tests/test_reader.py" in result["selected"]


class TestTestsTreeHelperImportClosure:
    """VTS-01: a changed tests-tree helper (tests/fixtures/*.py) is now an import-closure candidate."""

    def test_fixtures_helper_change_selects_direct_importer(self, tmp_path: Path) -> None:
        """Covers both the ast.ImportFrom and ast.Import branches of _module_imports_any."""
        _write(tmp_path, "tests/fixtures/ducklake_fakes.py", "def make_fake():\n    return 1\n")
        _write(
            tmp_path,
            "tests/test_uses_fake.py",
            "from tests.fixtures.ducklake_fakes import make_fake\n\ndef test_x():\n    make_fake()\n",
        )
        _write(
            tmp_path,
            "tests/test_bare_import.py",
            "import tests.fixtures.ducklake_fakes\n\ndef test_x():\n    tests.fixtures.ducklake_fakes.make_fake()\n",
        )
        _write(tmp_path, "tests/test_unrelated.py", "def test_y():\n    assert True\n")
        result = at.derive_affected_tests([("M", "tests/fixtures/ducklake_fakes.py")], repo_root=tmp_path)
        assert "tests/test_uses_fake.py" in result["selected"]
        assert result["manifest"]["provenance"]["tests/test_uses_fake.py"] == "import_closure_direct"
        assert "tests/test_bare_import.py" in result["selected"]
        assert "tests/test_unrelated.py" not in result["selected"]

    def test_predicate_and_empty_channel_branches(self, tmp_path: Path) -> None:
        rejected = ["tests/conftest.py", "tests/pkg/conftest.py", "tests/test_something.py", "scripts/foo.py"]
        assert not any(at._is_changed_tests_helper_py(p, ("tests",)) for p in rejected)
        assert at._is_changed_tests_helper_py("tests/fixtures/helper.py", ("tests",))
        assert at._tests_tree_import_closure_channel([], tmp_path, ("tests",)) == set()
        assert at._tests_tree_import_closure_channel(["tests/fixtures/ghost.py"], tmp_path, ("tests",)) == set()


class TestDeletedModuleStructuralRecall:
    """VTS-02: a deleted module's path-mention-free importer is selected structurally."""

    def test_deletion_selects_path_mention_free_importer_precisely(self, tmp_path: Path) -> None:
        """Must not match doomed_sibling (trailing word char) or doomed.child (trailing '.')."""
        _write(
            tmp_path,
            "tests/test_structural_importer.py",
            "import scripts.doomed\n\ndef test_x():\n    scripts.doomed.run()\n",
        )
        _write(
            tmp_path,
            "tests/test_sibling.py",
            "import scripts.doomed_sibling\n\ndef test_x():\n    scripts.doomed_sibling.run()\n",
        )
        _write(
            tmp_path,
            "tests/test_submodule_user.py",
            "import scripts.doomed.child\n\ndef test_x():\n    scripts.doomed.child.run()\n",
        )
        result = at.derive_affected_tests([("D", "scripts/doomed.py")], repo_root=tmp_path)
        assert "tests/test_structural_importer.py" in result["selected"]
        assert result["manifest"]["provenance"]["tests/test_structural_importer.py"] == "data_edge"
        assert "tests/test_sibling.py" not in result["selected"]
        assert "tests/test_submodule_user.py" not in result["selected"]
        assert at._deleted_py_dotted_patterns([("D", "docs/some.yaml")], tmp_path) == []

    def test_deleted_py_dotted_needles_align_with_patterns(self, tmp_path: Path) -> None:
        entries = [
            ("D", "scripts/doomed.py"),
            ("D", "docs/some.yaml"),
            ("D", "scripts/pkg/__init__.py"),
            ("A", "scripts/new.py"),
        ]
        patterns = at._deleted_py_dotted_patterns(entries, tmp_path)
        needles = at._deleted_py_dotted_needles(entries, tmp_path)
        assert needles == ["scripts.doomed", "scripts.pkg"]
        assert len(patterns) == len(needles)
        assert all(pattern.search(needle) for pattern, needle in zip(patterns, needles, strict=True))
