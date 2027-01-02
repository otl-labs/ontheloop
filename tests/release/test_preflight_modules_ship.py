"""The preflight modules that hold nothing of this repository ship; the predicates and sections that read it stay."""

from __future__ import annotations

import functools
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table
from scripts.checks.ops_governance.validate_reversal_stanzas import validate_reversal_stanzas
from scripts.preflight import decision_conditions as dc
from scripts.session import preflight

_CHECKOUT = Path(__file__).resolve().parents[2]
_SHIPPED = ("decision_conditions", "emergent_north_star", "review_dates")
_GENERIC = (
    "_common",
    "awaiting_proof",
    "env_git",
    "priority_queue",
    "recs_signals_source",
    "telemetry_health",
)
_OWN = {"roadmap_items_complete", "decision_index_bytes_exceed", "decision_entries_per_plan_exceed"}


def _stanza(tmp_path: Path, predicate: str, params: str) -> Path:
    path = tmp_path / "DECISIONS.md"
    path.write_text(
        "## Decision 901: Fixture\n\n```yaml reversal-conditions\ndecision: 901\nreview_by: 2999-01-01\n"
        "on_trigger: review it\nconditions:\n  - id: c1\n    kind: repo_state\n    description: d\n"
        f"    predicate: {predicate}\n    params: {params}\n```\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def not_loaded_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    """The monitor as a fresh process has it: its own predicates, and the repository's module not looked for yet."""
    own = {name: fn for name, fn in dc.predicate_registry().items() if name not in _OWN}
    monkeypatch.setattr(dc, "_PREDICATE_REGISTRY", own)
    monkeypatch.setattr(dc, "_GATE_EXEMPT", set())
    monkeypatch.setattr(dc, "_load_repository_predicates", functools.cache(dc._load_repository_predicates.__wrapped__))


def test_decision_conditions_ships_without_this_repositorys_predicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, not_loaded_yet: None
) -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    for name in _SHIPPED:
        row = table.resolve(f"scripts/preflight/{name}.py")
        assert row and (row.kind, row.bucket) == ("bucket", "core_engine"), name
    edges = release_import_boundary.read_side(_common.ROOT).edges
    assert sorted(edge for edge in edges if {f"scripts.preflight.{name}" for name in _SHIPPED} & set(edge)) == []

    monkeypatch.setitem(sys.modules, "scripts.preflight._repository_predicates", None)
    known = set(dc.predicate_registry())
    assert "ports_open_coupling_findings_exceed" in known and not _OWN & known
    (state,) = dc.evaluate(paths=[_stanza(tmp_path, "roadmap_items_complete", "{items: [T4.22]}")])
    assert (state.state, state.error) == (
        "MALFORMED",
        "condition 'c1' references unregistered predicate 'roadmap_items_complete'",
    )


def test_the_shipped_modules_load_without_the_modules_that_stay() -> None:
    stays = ["scripts.preflight._repository_predicates", "scripts.preflight.corpus_measures", "scripts.platform_roadmap_state"]
    code = (
        f"import sys; sys.modules.update(dict.fromkeys({stays!r})); from scripts.preflight import emergent_north_star, "
        "review_dates, decision_conditions; print(*decision_conditions.predicate_registry())"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=_CHECKOUT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert "ports_open_coupling_findings_exceed" in done.stdout.split() and not _OWN & set(done.stdout.split())


def test_the_gate_knows_this_repositorys_predicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, not_loaded_yet: None
) -> None:
    path = _stanza(tmp_path, "roadmap_items_complete", "{items: [T4.22, T4.23, T4.24]}")
    monkeypatch.setattr(dc, "decision_paths", lambda: [path])
    failed: list[str] = []
    validate_reversal_stanzas(failed)
    assert failed == []
    assert _OWN < set(dc.predicate_registry()) and "decision_entries_per_plan_exceed" in dc._GATE_EXEMPT


def test_the_monitor_run_as_a_script_knows_them_too(tmp_path: Path) -> None:
    path = _stanza(tmp_path, "decision_index_bytes_exceed", "{max_bytes: 999999999}")
    done = subprocess.run(
        [sys.executable, "-m", "scripts.preflight.decision_conditions", str(path)],
        cwd=_CHECKOUT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert (done.returncode, done.stdout) == (0, "Decision 901: not-due (review_by 2999-01-01)\n"), done.stderr


def test_a_module_that_cannot_be_loaded_is_never_read_as_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, not_loaded_yet: None
) -> None:
    def broken(name: str) -> None:
        raise ModuleNotFoundError("No module named 'other'", name="other")

    monkeypatch.setattr(dc, "importlib", SimpleNamespace(util=dc.importlib.util, import_module=broken))
    path = _stanza(tmp_path, "ports_open_coupling_findings_exceed", "{threshold: 999}")
    monkeypatch.setattr(dc, "decision_paths", lambda: [path])
    assert dc.preflight_bucket()["error"] == "No module named 'other'"
    failed: list[str] = []
    validate_reversal_stanzas(failed)
    assert failed == ["validate_reversal_stanzas: evaluate() raised: No module named 'other'"]


def test_a_predicate_is_never_registered_twice() -> None:
    with pytest.raises(ValueError, match="'roadmap_items_complete' is registered twice"):
        dc.predicate_registry() and dc.register_predicate("roadmap_items_complete")(lambda: True)


def test_the_generic_modules_import_only_shipped_code() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    for name in _GENERIC:
        row = table.resolve(f"scripts/preflight/{name}.py")
        assert row and (row.kind, row.bucket) == ("bucket", "core_engine"), name
    side = release_import_boundary.read_side(_common.ROOT)
    modules = {f"scripts.preflight.{name}" for name in _GENERIC}
    assert modules <= set(side.imports["scripts.session.preflight"])
    assert sorted(edge for edge in side.edges if modules & set(edge)) == []


def test_context_docs_imports_only_shipped_code() -> None:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve("scripts/preflight/context_docs.py")
    assert row and (row.kind, row.bucket) == ("bucket", "core_engine")
    edges = release_import_boundary.read_side(_common.ROOT).edges
    assert sorted(edge for edge in edges if "scripts.preflight.context_docs" in edge) == []
    code = (
        "import sys; sys.modules['scripts.data_quality_runner'] = None; from scripts.preflight import context_docs; "
        "print(sorted(context_docs.read_context_files(4)))"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=_CHECKOUT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert done.stdout == "['open_decisions_count', 'recommendations_count', 'roadmap_phase']\n"


def test_the_recs_alert_and_summary_modules_ship() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    for name in ("alerts", "recs_cache", "summary"):
        row = table.resolve(f"scripts/preflight/{name}.py")
        assert row and (row.kind, row.bucket) == ("bucket", "core_engine"), name
    edges = release_import_boundary.read_side(_common.ROOT).edges
    shipped = {f"scripts.preflight.{name}" for name in ("alerts", "recs_cache", "summary")} | {"scripts.session.preflight"}
    assert sorted(edge for edge in edges if shipped & set(edge)) == []


def test_preflight_loads_without_any_sibling_that_stays() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    siblings = [path for path in (_CHECKOUT / "scripts/preflight").glob("*.py") if path.stem != "__init__"]
    rows = {path.stem: table.resolve(f"scripts/preflight/{path.name}") for path in siblings}
    stays = sorted(f"scripts.preflight.{stem}" for stem, row in rows.items() if not row or row.bucket == "repository_only")
    assert "scripts.preflight._repository_sections" in stays and "scripts.preflight.sections" not in stays
    code = f"import sys; sys.modules.update(dict.fromkeys({stays!r})); import scripts.session.preflight"
    done = subprocess.run([sys.executable, "-c", code], cwd=_CHECKOUT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr


def test_the_entry_no_longer_passes_on_the_log_stores_names() -> None:
    assert [name for name in ("get_backend", "read_jsonl") if hasattr(preflight, name)] == []


def test_the_generic_modules_load_without_the_log_store_that_stays() -> None:
    code = (
        "import importlib, sys; sys.modules['scripts.s3_log_store'] = None\n"
        f"for name in {_GENERIC!r}: importlib.import_module('scripts.preflight.' + name)"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=_CHECKOUT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
