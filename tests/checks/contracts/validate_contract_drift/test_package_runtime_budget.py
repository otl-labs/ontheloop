"""The package runs the gate over this repository once (rec-6149): coverage_baseline times the whole package against
COVERAGE_TIMEOUT_SECONDS, and each real-tree run costs seconds. Counts runs, never seconds."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from . import conftest

_PACKAGE = Path(__file__).resolve().parent
_GATE = "validate_contract_drift"
_FIXTURE = "real_tree_run"

# Functions that may call the gate with no contracts_dir: over the real tree, with the condition the shared run cannot show,
# or with a fixture project made current.
_OWN_RUN = {
    ("conftest.py", "shared_real_tree_run"): "the shared run",
    ("test_provisional_and_clean.py", "test_real_live_contracts_pass"): "the baseline is unreachable (fake git)",
    ("test_ratchet.py", "test_the_gate_compares_the_rows_file_it_finds_itself"): "a fixture project is current (use_project)",
}


def _module_names(tree: ast.Module) -> set[str]:
    return {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}


def _reads_real_tree(call: ast.Call, module_names: set[str]) -> bool:
    """No contracts_dir override, or one that starts from a module-level name: a fixture tree starts from a local."""
    override = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "contracts_dir"), None)
    if override is None or (isinstance(override, ast.Constant) and override.value is None):
        return True
    return any(isinstance(n, ast.Name) and n.id in module_names for n in ast.walk(override))


def _direct_runs(source: str) -> set[str]:
    """Names of the functions in `source` that call the gate over the real tree, plus every import of the gate under
    another name (the scan matches calls by name). A call through a helper is out of its reach."""
    tree = ast.parse(source)
    names = _module_names(tree)
    found = {
        f"import as {alias.asname}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module != "scripts.checks.contracts"
        for alias in node.names
        if alias.name == _GATE and alias.asname not in (None, _GATE)
    }
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for call in ast.walk(function):
                if isinstance(call, ast.Call) and _GATE in (getattr(call.func, "id", None), getattr(call.func, "attr", None)):
                    if _reads_real_tree(call, names):
                        found.add(function.name)
    return found


def test_only_listed_functions_run_the_gate_over_the_real_tree() -> None:
    found = {(p.name, name) for p in sorted(_PACKAGE.glob("*.py")) for name in _direct_runs(p.read_text(encoding="utf-8"))}
    assert found == set(_OWN_RUN), f"ask for the {_FIXTURE} fixture, or list the function in _OWN_RUN with its reason"


@pytest.mark.parametrize(
    ("call", "flagged"),
    [
        ("validate_contract_drift(failed)", True),
        ("mod.validate_contract_drift(failed)", True),
        ("validate_contract_drift(failed, contracts_dir=None)", True),
        ("validate_contract_drift(failed, contracts_dir=REAL)", True),
        ("validate_contract_drift(failed, REAL / 'x')", True),
        ("validate_contract_drift(failed, contracts_dir=tmp_path / 'x')", False),
        ("other(failed)", False),
        ("from .conftest import validate_contract_drift as gate", True),
        ("from scripts.checks.contracts import validate_contract_drift as module", False),
    ],
)
def test_the_scan_tells_a_real_tree_call_from_a_fixture_call(call: str, flagged: bool) -> None:
    source = f"REAL = Path('docs/contracts')\ndef test_x(tmp_path):\n    failed = []\n    {call}\n"
    expected = {"import as gate" if call.startswith("from ") else "test_x"} if flagged else set()
    assert _direct_runs(source) == expected


def test_a_test_that_asks_for_the_shared_run_patches_nothing() -> None:
    """The run is kept for the whole process, so one made under a patch would be served to every later test."""
    asking = 0
    for path in sorted(_PACKAGE.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        askers = [f for f in functions if _FIXTURE in {a.arg for a in f.args.args}]
        asking += len(askers)
        for function in askers:
            assert {a.arg for a in function.args.args} <= {"self", _FIXTURE}, f"{path.name}::{function.name}"
        if askers:
            assert "autouse" not in {k.arg for n in ast.walk(tree) if isinstance(n, ast.Call) for k in n.keywords}, path.name
    assert asking


def test_the_gate_runs_once_however_many_tests_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []

    def gate(failed: list[str], *args: object, **kwargs: object) -> None:
        calls.append((args, kwargs))
        failed.append("a finding")
        print("a line")

    monkeypatch.setattr(conftest, "_REAL_TREE_RUNS", [])
    monkeypatch.setattr(conftest, _GATE, gate)
    first, second = conftest.shared_real_tree_run(), conftest.shared_real_tree_run()
    assert first is second
    assert calls == [((), {})]
    assert first.failed == ("a finding",)
    assert first.output == "a line\n"


def test_a_gate_that_raises_fails_every_test_that_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    def gate(failed: list[str]) -> None:
        raise RuntimeError("broken gate")

    monkeypatch.setattr(conftest, "_REAL_TREE_RUNS", [])
    monkeypatch.setattr(conftest, _GATE, gate)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="broken gate"):
            conftest.shared_real_tree_run()
