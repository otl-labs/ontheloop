"""Unit tests for scripts/dependency_graph.py over a fixture module tree."""

import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import patch

import networkx as nx
import pytest

import scripts.extract_imports  # noqa: F401  warm the lazy import so ast.parse patches are exact
from tests.fixtures.declared_testpaths import declare_source_roots


@pytest.fixture(autouse=True)
def _declared_source_roots(tmp_path: Path) -> None:
    declare_source_roots(tmp_path)


_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "dependency_graph.py"
_spec = importlib.util.spec_from_file_location("dependency_graph", _SCRIPT_PATH)
_dg = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(_dg)  # type: ignore[union-attr]
sys.modules["dependency_graph"] = _dg

build_graph = _dg.build_graph
roots = _dg.roots
reverse_deps = _dg.reverse_deps
forward_closure = _dg.forward_closure
reachable_from_roots = _dg.reachable_from_roots
to_export_dict = _dg.to_export_dict
check_export_freshness = _dg.check_export_freshness
KNOWN_UNSOUND = _dg.KNOWN_UNSOUND
_file_to_module = _dg._file_to_module
_has_entry_point = _dg._has_entry_point
_gather_roots = _dg._gather_roots


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------


def _make_fixture(tmp_path: Path) -> Path:
    """Create a minimal fixture module tree with known edges.

    Layout:
      src/__init__.py
      src/pkg/__init__.py
      src/pkg/module_a.py  -- imports scripts.helper (absolute)
      src/pkg/module_b.py  -- imports src.pkg.module_a via relative (from . import module_a)
      scripts/__init__.py
      scripts/helper.py    -- no first-party imports
      scripts/entrypoint.py -- def main(); imports scripts.helper
      tests/test_stuff.py  -- pytest test file (for root detection)
    """
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "module_a.py").write_text("from scripts.helper import do_stuff\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "module_b.py").write_text("from . import module_a\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "scripts" / "helper.py").write_text("def do_stuff():\n    pass\n", encoding="utf-8")
    (tmp_path / "scripts" / "entrypoint.py").write_text(
        "from scripts.helper import do_stuff\n\ndef main():\n    do_stuff()\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_stuff.py").write_text("def test_placeholder():\n    pass\n", encoding="utf-8")
    return tmp_path


def _make_rich_fixture(tmp_path: Path) -> Path:
    """_make_fixture plus a package facade, a patch-string test, a __main__ entry point and an
    unparseable file: one tree exercising every edge- and root-producing pass."""
    root = _make_fixture(tmp_path)
    (root / "src" / "pkg" / "impl.py").write_text("def helper():\n    pass\n", encoding="utf-8")
    (root / "src" / "pkg" / "__init__.py").write_text("from src.pkg.impl import helper\n", encoding="utf-8")
    (root / "src" / "broken.py").write_text("def (:\n", encoding="utf-8")
    (root / "scripts" / "consumer.py").write_text(
        'from src.pkg import helper\n\nif __name__ == "__main__":\n    helper()\n', encoding="utf-8"
    )
    (root / "tests" / "test_patching.py").write_text(
        'from unittest.mock import patch\n\ndef test_x():\n    with patch("scripts.helper.do_stuff"):\n        pass\n',
        encoding="utf-8",
    )
    return root


class TestBuildGraph:
    """Tests for build_graph() over the fixture tree."""

    def test_module_nodes_present(self, tmp_path: Path) -> None:
        """Nodes for all .py files in src/ scripts/ tests/ are present."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "src.pkg.module_a" in graph
        assert "src.pkg.module_b" in graph
        assert "scripts.helper" in graph
        assert "scripts.entrypoint" in graph
        assert "tests.test_stuff" in graph

    def test_absolute_import_edge(self, tmp_path: Path) -> None:
        """module_a -> scripts.helper edge from absolute 'from scripts.helper import ...'."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.has_edge("src.pkg.module_a", "scripts.helper")

    def test_relative_import_edge(self, tmp_path: Path) -> None:
        """module_b -> src.pkg.module_a edge from relative 'from . import module_a'."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.has_edge("src.pkg.module_b", "src.pkg.module_a")

    def test_scripts_star_edge(self, tmp_path: Path) -> None:
        """entrypoint -> scripts.helper edge from 'from scripts.helper import ...'."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.has_edge("scripts.entrypoint", "scripts.helper")

    def test_no_self_edges(self, tmp_path: Path) -> None:
        """No module has an edge to itself."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        for u, v in graph.edges():
            assert u != v

    def test_kind_attribute(self, tmp_path: Path) -> None:
        """All nodes added by build_graph have kind='module' in module granularity."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        for n, data in graph.nodes(data=True):
            assert data.get("kind") == "module", f"{n} has kind={data.get('kind')!r}"


class TestRoots:
    """Tests for root set assembly."""

    def test_entrypoint_is_root(self, tmp_path: Path) -> None:
        """scripts.entrypoint has def main() -> is_root=True."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "scripts.entrypoint" in roots(graph)

    def test_test_file_is_root(self, tmp_path: Path) -> None:
        """tests/test_stuff.py is a root (pytest surface)."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "tests.test_stuff" in roots(graph)

    def test_helper_not_root(self, tmp_path: Path) -> None:
        """scripts.helper has no entry point -> not a root."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "scripts.helper" not in roots(graph)

    def test_gather_roots_requires_caller_supplied_entry_points(self, tmp_path: Path) -> None:
        """The dead self-derivation branch is gone -- the sole caller (build_graph) always hands
        over the entry points from its single walk, so the argument is required and is honoured
        verbatim; _gather_roots never re-walks src/ and scripts/ to re-derive them."""
        root = _make_rich_fixture(tmp_path)
        with pytest.raises(TypeError):
            _gather_roots(root)
        assert {"scripts.consumer", "tests.test_stuff"} <= _gather_roots(root, frozenset({"scripts.consumer"}))
        assert "scripts.consumer" not in _gather_roots(root, frozenset())


class TestReverseDeps:
    """Tests for reverse_deps()."""

    def test_reverse_deps_of_helper(self, tmp_path: Path) -> None:
        """Both module_a and entrypoint import helper."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        rdeps = reverse_deps(graph, "scripts.helper")
        assert "src.pkg.module_a" in rdeps
        assert "scripts.entrypoint" in rdeps
        assert rdeps == sorted(rdeps)

    def test_reverse_deps_of_unknown_module(self, tmp_path: Path) -> None:
        """Unknown module returns empty list."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert reverse_deps(graph, "nonexistent.module") == []


class TestForwardClosure:
    """Tests for forward_closure()."""

    def test_forward_closure_of_entrypoint(self, tmp_path: Path) -> None:
        """entrypoint -> helper is in its forward closure."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        closure = forward_closure(graph, "scripts.entrypoint")
        assert "scripts.helper" in closure
        assert closure == sorted(closure)

    def test_forward_closure_of_module_b(self, tmp_path: Path) -> None:
        """module_b -> module_a -> helper: transitive closure includes helper."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        closure = forward_closure(graph, "src.pkg.module_b")
        assert "src.pkg.module_a" in closure
        assert "scripts.helper" in closure

    def test_forward_closure_of_leaf(self, tmp_path: Path) -> None:
        """Leaf node with no outgoing edges has empty closure."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert forward_closure(graph, "scripts.helper") == []

    def test_forward_closure_unknown(self, tmp_path: Path) -> None:
        """Unknown module returns empty list."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert forward_closure(graph, "nonexistent") == []


class TestReachableFromRoots:
    """Tests for reachable_from_roots()."""

    def test_helper_reachable_via_entrypoint_root(self, tmp_path: Path) -> None:
        """scripts.helper is reachable because scripts.entrypoint (a root) imports it."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert reachable_from_roots(graph, "scripts.helper") is True

    def test_module_a_reachable_via_module_b_chain(self, tmp_path: Path) -> None:
        """src.pkg.module_a is reachable transitively: caller -> module_b -> module_a."""
        root = _make_fixture(tmp_path)
        (tmp_path / "scripts" / "caller.py").write_text(
            "from src.pkg.module_b import something\n\ndef main():\n    pass\n", encoding="utf-8"
        )
        graph = build_graph(repo_root=root)
        assert graph.has_edge("scripts.caller", "src.pkg.module_b"), "direct edge must exist"
        assert reachable_from_roots(graph, "src.pkg.module_a") is True

    def test_root_itself_is_reachable(self, tmp_path: Path) -> None:
        """A root module is trivially reachable from the root set."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        root_set = roots(graph)
        for r in root_set:
            assert reachable_from_roots(graph, r) is True

    def test_unknown_module_not_reachable(self, tmp_path: Path) -> None:
        """A module not in the graph is not reachable."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert reachable_from_roots(graph, "nonexistent.module") is False


class TestExportDeterminism:
    """Tests for to_export_dict() determinism and structure."""

    def test_required_top_level_keys(self, tmp_path: Path) -> None:
        """Export dict has edges, metadata, nodes, roots, symbol_nodes keys."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        exported = to_export_dict(graph)
        assert "edges" in exported
        assert "metadata" in exported
        assert "nodes" in exported
        assert "roots" in exported
        assert "symbol_nodes" in exported

    def test_known_unsound_in_export(self, tmp_path: Path) -> None:
        """Export metadata embeds the KNOWN_UNSOUND list."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        exported = to_export_dict(graph)
        assert "known_unsound" in exported["metadata"]
        assert exported["metadata"]["known_unsound"] is KNOWN_UNSOUND

    def test_nodes_sorted(self, tmp_path: Path) -> None:
        """nodes list is sorted."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        exported = to_export_dict(graph)
        assert exported["nodes"] == sorted(exported["nodes"])

    def test_edges_sorted(self, tmp_path: Path) -> None:
        """edges list is sorted by (from, to)."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        exported = to_export_dict(graph)
        edge_tuples = [(e["from"], e["to"]) for e in exported["edges"]]
        assert edge_tuples == sorted(edge_tuples)

    def test_json_byte_identical_across_runs(self, tmp_path: Path) -> None:
        """Two serializations of the same graph produce identical JSON bytes."""
        root = _make_fixture(tmp_path)
        graph1 = build_graph(repo_root=root)
        graph2 = build_graph(repo_root=root)
        j1 = json.dumps(to_export_dict(graph1), indent=2, sort_keys=True)
        j2 = json.dumps(to_export_dict(graph2), indent=2, sort_keys=True)
        assert j1 == j2

    def test_symbol_nodes_empty_in_module_granularity(self, tmp_path: Path) -> None:
        """symbol_nodes is empty when granularity is module (default)."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        exported = to_export_dict(graph)
        assert exported["symbol_nodes"] == []


class TestSymbolGranularity:
    """Tests for symbol-level enrichment layer."""

    def test_symbol_nodes_added(self, tmp_path: Path) -> None:
        """Symbol granularity adds function/class nodes for top-level defs."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root, granularity="symbol")
        symbol_nodes = [n for n, d in graph.nodes(data=True) if d.get("kind") == "symbol"]
        assert len(symbol_nodes) > 0

    def test_entrypoint_main_symbol_exists(self, tmp_path: Path) -> None:
        """scripts.entrypoint.main is a symbol node."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root, granularity="symbol")
        assert "scripts.entrypoint.main" in graph

    def test_helper_do_stuff_symbol_exists(self, tmp_path: Path) -> None:
        """scripts.helper.do_stuff is a symbol node."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root, granularity="symbol")
        assert "scripts.helper.do_stuff" in graph

    def test_export_symbol_nodes_populated(self, tmp_path: Path) -> None:
        """Export with symbol granularity populates symbol_nodes list."""
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root, granularity="symbol")
        exported = to_export_dict(graph)
        assert len(exported["symbol_nodes"]) > 0
        assert exported["symbol_nodes"] == sorted(exported["symbol_nodes"])


class TestKnownUnsound:
    """Tests for KNOWN_UNSOUND enumeration."""

    def test_known_unsound_has_three_entries(self) -> None:
        """KNOWN_UNSOUND enumerates exactly 3 blind spots."""
        assert len(KNOWN_UNSOUND) == 3

    def test_getattr_present(self) -> None:
        patterns = [e["pattern"] for e in KNOWN_UNSOUND]
        assert "getattr" in patterns

    def test_string_keyed_dispatch_present(self) -> None:
        patterns = [e["pattern"] for e in KNOWN_UNSOUND]
        assert "string-keyed dispatch" in patterns

    def test_importlib_present(self) -> None:
        patterns = [e["pattern"] for e in KNOWN_UNSOUND]
        assert "importlib.spec_from_file_location" in patterns


class TestFacadeInitPackageNode:
    """Soundness patch (i), Decision affected-set-selection: __init__.py facade re-exports
    (Decision 124) are graph nodes, so an importer of the PACKAGE (not a specific submodule)
    keeps its edge instead of silently dropping it."""

    def _make_facade_fixture(self, tmp_path: Path) -> Path:
        (tmp_path / "scripts" / "pkg").mkdir(parents=True)
        (tmp_path / "scripts" / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / "scripts" / "pkg" / "__init__.py").write_text("from scripts.pkg.impl import helper\n", encoding="utf-8")
        (tmp_path / "scripts" / "pkg" / "impl.py").write_text("def helper():\n    pass\n", encoding="utf-8")
        (tmp_path / "scripts" / "consumer.py").write_text(
            "from scripts.pkg import helper\n\ndef main():\n    helper()\n", encoding="utf-8"
        )
        return tmp_path

    def test_package_init_is_a_graph_node(self, tmp_path: Path) -> None:
        root = self._make_facade_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "scripts.pkg" in graph

    def test_facade_reexport_edge_from_init_to_impl(self, tmp_path: Path) -> None:
        """The facade's own re-export (`from scripts.pkg.impl import helper` inside __init__.py)
        produces a real graph edge scripts.pkg -> scripts.pkg.impl."""
        root = self._make_facade_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.has_edge("scripts.pkg", "scripts.pkg.impl")

    def test_consumer_of_package_facade_edge_not_dropped(self, tmp_path: Path) -> None:
        """`from scripts.pkg import helper` (importing the PACKAGE) must land an edge on the
        scripts.pkg node -- previously __init__.py was skipped entirely so this edge was lost."""
        root = self._make_facade_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.has_edge("scripts.consumer", "scripts.pkg")

    def test_consumer_is_reverse_dep_of_package(self, tmp_path: Path) -> None:
        root = self._make_facade_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "scripts.consumer" in reverse_deps(graph, "scripts.pkg")

    def test_init_node_has_module_kind(self, tmp_path: Path) -> None:
        root = self._make_facade_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.nodes["scripts.pkg"].get("kind") == "module"


class TestPatchStringModuleEdges:
    """Soundness patch (ii), Decision affected-set-selection: a string-constant module path
    (e.g. a mock.patch("scripts.x.y") target) is unioned into the graph as an edge, even though
    no `import` statement exists."""

    def _make_patch_string_fixture(self, tmp_path: Path) -> Path:
        (tmp_path / "scripts").mkdir(parents=True)
        (tmp_path / "scripts" / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / "scripts" / "target_module.py").write_text("def run():\n    pass\n", encoding="utf-8")
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / "tests" / "test_target_module.py").write_text(
            'from unittest.mock import patch\n\ndef test_x():\n    with patch("scripts.target_module.run"):\n        pass\n',
            encoding="utf-8",
        )
        return tmp_path

    def test_patch_string_edge_added(self, tmp_path: Path) -> None:
        root = self._make_patch_string_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.has_edge("tests.test_target_module", "scripts.target_module")

    def test_patch_string_resolves_module_attribute_to_module_node(self, tmp_path: Path) -> None:
        """The mock target string names an ATTRIBUTE (scripts.target_module.run), not the bare
        module -- the edge must resolve to the longest existing module-node prefix."""
        root = self._make_patch_string_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "scripts.target_module.run" not in graph
        assert graph.has_edge("tests.test_target_module", "scripts.target_module")

    def test_patch_string_target_is_reverse_dep(self, tmp_path: Path) -> None:
        root = self._make_patch_string_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert "tests.test_target_module" in reverse_deps(graph, "scripts.target_module")

    def test_non_matching_string_constant_adds_no_edge(self, tmp_path: Path) -> None:
        """An arbitrary string constant that doesn't match the src|scripts dotted-path shape
        must not be treated as a patch-string target."""
        root = self._make_patch_string_fixture(tmp_path)
        (root / "scripts" / "consumer.py").write_text('X = "not.a.module.path.at.all.blah"\n', encoding="utf-8")
        graph = build_graph(repo_root=root)
        assert graph.out_degree("scripts.consumer") == 0

    def test_unresolvable_dotted_string_adds_no_edge(self, tmp_path: Path) -> None:
        """A string matching the src|scripts shape but naming no real module/attribute in the
        graph resolves to nothing (no phantom edge)."""
        root = self._make_patch_string_fixture(tmp_path)
        (root / "scripts" / "consumer.py").write_text('X = "scripts.nonexistent_module.some_attr"\n', encoding="utf-8")
        graph = build_graph(repo_root=root)
        assert graph.out_degree("scripts.consumer") == 0


class TestEdgeKinds:
    """Every build_graph edge carries a `kind` attribute (D2-3 prerequisite): "import" for a real
    import edge, "patch_string" for a bare-string-literal edge (Decision 169's manifest
    driver->check edge and every mock.patch target), "call" for a symbol-granularity call edge.

    The patch-string edges STAY in the graph -- only a consumer that explicitly filters
    (import_subgraph) sees a difference, so no default traversal moves.
    """

    def _kinds(self, graph: nx.DiGraph) -> set[str]:
        return {data.get("kind") for _u, _v, data in graph.edges(data=True)}

    def test_import_edge_carries_kind_import(self, tmp_path: Path) -> None:
        root = _make_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.edges["src.pkg.module_a", "scripts.helper"]["kind"] == _dg.EDGE_KIND_IMPORT

    def test_patch_string_edge_carries_kind_patch_string(self, tmp_path: Path) -> None:
        root = _make_rich_fixture(tmp_path)
        graph = build_graph(repo_root=root)
        assert graph.edges["tests.test_patching", "scripts.helper"]["kind"] == _dg.EDGE_KIND_PATCH_STRING

    def test_both_kinds_present_on_the_rich_fixture(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        assert self._kinds(graph) == {_dg.EDGE_KIND_IMPORT, _dg.EDGE_KIND_PATCH_STRING}

    def test_every_edge_has_a_kind(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        assert None not in self._kinds(graph)

    def test_symbol_call_edge_carries_kind_call(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path), granularity="symbol")
        assert graph.edges["scripts.entrypoint.main", "scripts.helper"]["kind"] == _dg.EDGE_KIND_CALL

    def test_kind_counts_partition_the_edge_set(self, tmp_path: Path) -> None:
        """Counts sane: the per-kind edge lists are disjoint and sum to the whole edge set."""
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path), granularity="symbol")
        by_kind = [_dg.edges_of_kind(graph, k) for k in (_dg.EDGE_KIND_IMPORT, _dg.EDGE_KIND_PATCH_STRING, _dg.EDGE_KIND_CALL)]
        flat = [edge for group in by_kind for edge in group]
        assert all(group for group in by_kind)
        assert len(flat) == len(set(flat)) == graph.number_of_edges()

    def test_a_real_import_wins_over_a_patch_string_naming_the_same_module(self, tmp_path: Path) -> None:
        """A module that BOTH imports X and mentions "X.attr" as a string must keep kind="import"
        -- otherwise the string pass would silently delete a real import edge from the
        import-only view, which is a fail-open recall bug in every consumer of that view."""
        root = _make_fixture(tmp_path)
        (root / "scripts" / "dual.py").write_text(
            'from scripts.helper import do_stuff\n\nTARGET = "scripts.helper.do_stuff"\n', encoding="utf-8"
        )
        graph = build_graph(repo_root=root)
        assert graph.edges["scripts.dual", "scripts.helper"]["kind"] == _dg.EDGE_KIND_IMPORT

    def test_a_real_import_wins_over_a_symbol_node_colliding_with_that_module(self, tmp_path: Path) -> None:
        """The symbol layer names a symbol f"{module}.{name}", which can COLLIDE with a real
        module node -- here `def module_a` in src/pkg/__init__.py yields "src.pkg.module_a",
        already a module. The call pass must leave that module's own kind="import" edge alone;
        retagging it kind="call" would silently drop a real import from import_subgraph."""
        root = _make_fixture(tmp_path)
        (root / "src" / "pkg" / "__init__.py").write_text(
            "from scripts.helper import do_stuff\n\n\ndef module_a():\n    do_stuff()\n", encoding="utf-8"
        )
        graph = build_graph(repo_root=root, granularity="symbol")
        assert graph.edges["src.pkg.module_a", "scripts.helper"]["kind"] == _dg.EDGE_KIND_IMPORT
        assert _dg.import_subgraph(graph).has_edge("src.pkg.module_a", "scripts.helper")

    def test_edges_of_kind_is_sorted_and_filters(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        patch_edges = _dg.edges_of_kind(graph, _dg.EDGE_KIND_PATCH_STRING)
        assert patch_edges == sorted(patch_edges)
        assert patch_edges == [("tests.test_patching", "scripts.helper")]

    def test_edges_of_kind_unknown_kind_is_empty(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        assert _dg.edges_of_kind(graph, "no_such_kind") == []


class TestImportSubgraph:
    """import_subgraph() is the kind-filtered accessor: same nodes, import edges only."""

    def test_view_drops_patch_string_edges(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        view = _dg.import_subgraph(graph)
        assert graph.has_edge("tests.test_patching", "scripts.helper")
        assert not view.has_edge("tests.test_patching", "scripts.helper")

    def test_view_keeps_import_edges_and_nodes(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        view = _dg.import_subgraph(graph)
        assert sorted(view.nodes) == sorted(graph.nodes)
        assert view.has_edge("src.pkg.module_a", "scripts.helper")

    def test_view_edge_set_equals_the_import_kind_edges(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        assert sorted(_dg.import_subgraph(graph).edges) == _dg.edges_of_kind(graph, _dg.EDGE_KIND_IMPORT)

    def test_descendants_shrink_under_the_view(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        assert "scripts.helper" in nx.descendants(graph, "tests.test_patching")
        assert nx.descendants(_dg.import_subgraph(graph), "tests.test_patching") == set()

    def test_view_does_not_mutate_the_source_graph(self, tmp_path: Path) -> None:
        graph = build_graph(repo_root=_make_rich_fixture(tmp_path))
        before = sorted(graph.edges)
        _dg.import_subgraph(graph)
        assert sorted(graph.edges) == before


class TestCheckExportFreshness:
    """Tests for check_export_freshness()."""

    def test_no_op_when_no_committed_export(self, tmp_path: Path) -> None:
        """Freshness check is a no-op when docs/dependency-graph.json does not exist."""
        export_path = tmp_path / "docs" / "dependency-graph.json"
        with patch.object(_dg, "_EXPORT_PATH", export_path):
            failed: list[str] = []
            check_export_freshness(failed)
        assert not failed

    def test_fails_on_drift(self, tmp_path: Path) -> None:
        """Freshness check fails when committed export content differs from current graph."""
        export_path = tmp_path / "docs" / "dependency-graph.json"
        export_path.parent.mkdir(parents=True)
        stale_content = {"nodes": ["stale.module"], "edges": [], "roots": [], "metadata": {}, "symbol_nodes": []}
        export_path.write_text(json.dumps(stale_content), encoding="utf-8")
        with patch.object(_dg, "_EXPORT_PATH", export_path):
            failed: list[str] = []
            check_export_freshness(failed)
        assert len(failed) == 1
        assert "stale" in failed[0].lower() or "drift" in failed[0].lower() or "dependency graph" in failed[0].lower()

    def test_passes_when_export_matches_current(self, tmp_path: Path) -> None:
        """Freshness check passes when the committed export matches the current graph."""
        root = _make_fixture(tmp_path / "repo")
        declare_source_roots(root)
        export_path = tmp_path / "dependency-graph.json"
        with patch.object(_dg, "_REPO_ROOT", root), patch.object(_dg, "_EXPORT_PATH", export_path):
            graph = build_graph(repo_root=root)
            current = to_export_dict(graph)
            export_path.write_text(json.dumps(current, indent=2, sort_keys=True), encoding="utf-8")
            failed: list[str] = []
            check_export_freshness(failed)
        assert not failed


def test_reachable_import_view_matches_the_full_graph_closures(tmp_path: Path) -> None:
    root = _make_rich_fixture(tmp_path)
    full = _dg.import_subgraph(build_graph(repo_root=root))
    view = _dg.reachable_import_view(root, list(full.nodes))
    assert set(view.nodes) == set(full.nodes)
    assert all(nx.descendants(view, n) == nx.descendants(full, n) for n in full.nodes)
    edge = next(iter(full.edges))
    cut = _dg.reachable_import_view(root, [edge[0]], {edge[0]: [edge[1]]})
    assert cut.has_edge(*edge) and not list(cut.successors(edge[1]))
