"""Tests for validate_dependency_graph_freshness() -- the Decision 80 freshness gate."""

from pathlib import Path

from scripts.checks import _common
from scripts.checks.deps.validate_dependency_graph_freshness import validate_dependency_graph_freshness
from tests.fixtures.declared_outcome import declared


class TestDependencyGraphFreshness:
    """Tests for validate_dependency_graph_freshness() -- the Decision 80 freshness gate."""

    def test_no_op_when_export_absent(self, tmp_path: Path) -> None:
        """No failure when docs/dependency-graph.json does not exist."""
        from unittest.mock import patch as _patch

        missing = tmp_path / "nonexistent.json"
        with _patch("scripts.dependency_graph._export_path", return_value=missing):
            failed: list[str] = []
            validate_dependency_graph_freshness(failed)
        assert not failed

    def test_fails_when_export_is_stale(self, tmp_path: Path) -> None:
        """A failure is appended when the committed export differs from the current graph."""
        import json
        from unittest.mock import patch as _patch

        export_path = tmp_path / "dependency-graph.json"
        stale = {"nodes": ["stale.module"], "edges": [], "roots": [], "metadata": {}, "symbol_nodes": []}
        export_path.write_text(json.dumps(stale), encoding="utf-8")
        with _patch("scripts.dependency_graph._export_path", return_value=export_path):
            failed: list[str] = []
            validate_dependency_graph_freshness(failed)
        assert len(failed) == 1
        msg = failed[0].lower()
        assert "stale" in msg or "drift" in msg or "dependency graph" in msg


class TestDependencyGraphFreshnessReporting:
    """The import-failure arm and the PASS summary line -- neither is reached by the two
    incumbent tests, both of which only inspect `failed`."""

    def test_import_failure_appends_a_failure(self, capsys) -> None:
        """A dependency_graph import that raises drives the except-branch append."""
        import sys
        from unittest.mock import patch as _patch

        with _patch.dict(sys.modules, {"scripts.dependency_graph": None}):
            failed: list[str] = []
            validate_dependency_graph_freshness(failed)

        assert failed == ["Dependency graph freshness"]
        assert "Could not import dependency_graph" in capsys.readouterr().out

    def test_clean_run_prints_the_pass_summary(self, tmp_path: Path, capsys) -> None:
        """No new failure -> the PASS summary line is printed."""
        from unittest.mock import patch as _patch

        missing = tmp_path / "nonexistent.json"
        with _patch("scripts.dependency_graph._export_path", return_value=missing):
            failed: list[str] = []
            validate_dependency_graph_freshness(failed)

        assert failed == []
        assert "PASS: dependency graph export is current" in capsys.readouterr().out


def test_declares_a_skip_without_an_export_and_one_export_with_it(tmp_path: Path) -> None:
    from unittest.mock import patch as _patch

    export = tmp_path / "dependency-graph.json"
    with _patch("scripts.dependency_graph._export_path", return_value=export):
        assert declared(validate_dependency_graph_freshness) == ("skipped", "no dependency graph export is committed")
        export.write_text("{}", encoding="utf-8")
        with _patch("scripts.dependency_graph.check_export_freshness"):
            assert declared(validate_dependency_graph_freshness) == ("examined", 1)


def test_puts_the_root_on_the_path_only_while_it_runs(tmp_path: Path) -> None:
    import sys
    from unittest.mock import patch as _patch

    root = str(_common.ROOT)
    seen: list[bool] = []
    with (
        _patch.object(sys, "path", [p for p in sys.path if p != root]),
        _patch("scripts.dependency_graph._export_path", return_value=tmp_path / "absent.json"),
        _patch("scripts.dependency_graph.check_export_freshness", lambda failed: seen.append(root in sys.path)),
    ):
        validate_dependency_graph_freshness([])
        assert root not in sys.path
    assert seen == [True]


def test_the_declaration_asks_the_graph_module_whether_an_export_is_committed() -> None:
    from unittest.mock import patch as _patch

    with _patch("scripts.dependency_graph.check_export_freshness"):
        with _patch("scripts.dependency_graph.export_is_committed", return_value=True):
            assert declared(validate_dependency_graph_freshness) == ("examined", 1)
        with _patch("scripts.dependency_graph.export_is_committed", return_value=False):
            assert declared(validate_dependency_graph_freshness)[0] == "skipped"
