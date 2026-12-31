"""rec-6258: the ratchet rule is stated once in marker-grammar.yaml#ratchets; the registries point at it."""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
GRAMMAR_REL = "docs/contracts/marker-grammar.yaml"
POINTER_RE = re.compile(r"^\s*#\s*Ratchet rule:\s*docs/contracts/marker-grammar\.yaml#ratchets row (\w+)\s*$")
RESTATEMENT_RE = re.compile(
    r"ratchets?[ -](?:up|down)[ -]only|shrink[ -]only|strictly\s+shrinking|requires?\s+a\s+manual,?\s+reviewable"
    r"|no\s+marker\s+escape|never\s+grow|always\s+(?:free|unrestricted)|(?:needs|carrying)\s+an\s+inline",
    re.IGNORECASE,
)
SPEC_ROW_KEYS = {"id", "specs", "default"}
NONE_ROW_KEYS = {"id", "role", "direction", "default", "guard"}
DIRECTIONS = {"up", "down", "growth"}
SCAN_ROOTS = ("config", "docs/contracts")


def _grammar() -> dict[str, Any]:
    return yaml.safe_load((ROOT / GRAMMAR_REL).read_text(encoding="utf-8"))


def _ratchets() -> dict[str, Any]:
    return _grammar()["ratchets"]


def _resolve(ref: str) -> Any:
    module, _, attr = ref.partition(":")
    return getattr(importlib.import_module(module), attr)


def _spec_of(ref: str) -> Any:
    from scripts.checks._marker_guard import RegistrySpec  # noqa: PLC0415

    found = _resolve(ref)
    spec = found() if callable(found) and not isinstance(found, RegistrySpec) else found
    assert isinstance(spec, RegistrySpec), ref
    return spec


def _spec_rel(spec: Any) -> str:
    from scripts.checks import _marker_guard  # noqa: PLC0415

    reader = getattr(_marker_guard, "registry_rel", None)
    return str(reader(spec)) if reader is not None else str(spec.rel_path)


def _role_rel(role: str) -> str:
    from scripts.paths import role_rel  # noqa: PLC0415

    return role_rel(role)


def _row_file(row: dict[str, Any]) -> str:
    if "specs" in row:
        return _spec_rel(_spec_of(row["specs"][0]))
    return _role_rel(row["role"])


def _files_to_ids() -> dict[str, set[str]]:
    mapping: dict[str, set[str]] = {}
    for row in _ratchets()["rows"]:
        mapping.setdefault(_row_file(row), set()).add(row["id"])
    return mapping


def _module_rel(ref: str) -> str:
    return ref.partition(":")[0].replace(".", "/") + ".py"


def _comment_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.lstrip().startswith("#")]


def _restating(lines: list[str]) -> list[str]:
    return [line for line in lines if RESTATEMENT_RE.search(line)]


def test_ratchet_rows_resolve() -> None:
    from scripts.checks import registry  # noqa: PLC0415
    from scripts.paths import role as _role  # noqa: PLC0415
    from scripts.paths import role_table  # noqa: PLC0415

    table = _ratchets()
    assert {"rule", "fields", "rows", "not_rows"} <= set(table)
    ids = [row["id"] for row in table["rows"]]
    assert len(ids) == len(set(ids))
    tokens = _grammar()["tokens"]
    checks = registry.all_checks()
    roles = role_table()
    structural = yaml.safe_load(_role("structural_size_classes").read_text(encoding="utf-8"))
    for row in table["rows"]:
        default = row["default"]
        if "specs" in row:
            assert set(row) == SPEC_ROW_KEYS, row["id"]
            specs = [_spec_of(ref) for ref in row["specs"]]
            assert all(spec.token in tokens for spec in specs), row["id"]
            assert len({_spec_rel(spec) for spec in specs}) == 1, row["id"]
        else:
            assert set(row) - {"seed"} == NONE_ROW_KEYS, row["id"]
            assert row["role"] in roles and row["direction"] in DIRECTIONS and row["guard"] in checks, row["id"]
            if "seed" in row:
                assert isinstance(_resolve(row["seed"]), (set, frozenset)), row["id"]
        assert (default == "absent") == ("specs" not in row), row["id"]
        if default in ("absent", "none"):
            continue
        if "#" in default:
            role, _, key = default.partition("#")
            assert role == "structural_size_classes" and key in structural, row["id"]
        else:
            value = _resolve(default)
            assert isinstance(value, (int, float)) and not isinstance(value, bool), row["id"]
    r1, r3 = (next(row for row in table["rows"] if row["id"] == rid) for rid in ("composite_r1", "composite_r3"))
    assert r1["direction"] == _spec_of(r3["specs"][0]).gated_direction
    for entry in table["not_rows"]:
        assert (ROOT / entry["path"]).exists(), entry["path"]
        if entry["kind"] == "non_ratchet":
            assert entry["reason"], entry["path"]
        else:
            assert entry["kind"] == "deferred" and re.fullmatch(r"rec-\d+", entry["rec"]), entry["path"]


def _classified_paths() -> set[str]:
    table = _ratchets()
    paths = {entry["path"] for entry in table["not_rows"]}
    for row in table["rows"]:
        if "specs" in row:
            paths |= {_module_rel(ref) for ref in row["specs"]}
        else:
            paths.add(_row_file(row))
    return paths


def test_every_spec_module_is_classified() -> None:
    # Module-grained: a second RegistrySpec added to an already-classified module is not caught.
    classified = _classified_paths()
    unclassified = []
    for path in sorted((ROOT / "scripts").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if "/_marker_guard" in rel or "__pycache__" in rel:
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?<!class )RegistrySpec\(", text) and rel not in classified:
            unclassified.append(rel)
    assert unclassified == []


def test_every_restating_file_is_classified() -> None:
    classified = _classified_paths() | set(_files_to_ids())
    candidates = [path for base in SCAN_ROOTS for path in sorted((ROOT / base).rglob("*")) if path.suffix in (".yaml", ".yml")]
    candidates.append(ROOT / ".importlinter")
    unclassified = []
    for path in candidates:
        rel = path.relative_to(ROOT).as_posix()
        if rel == GRAMMAR_REL or rel in classified or not path.is_file():
            continue
        if _restating(_comment_lines(path.read_text(encoding="utf-8"))):
            unclassified.append(rel)
    assert unclassified == []


def test_ratchet_files_point_to_their_rows() -> None:
    wrong = {}
    for rel, ids in _files_to_ids().items():
        found = {m.group(1) for line in (ROOT / rel).read_text(encoding="utf-8").splitlines() if (m := POINTER_RE.match(line))}
        if found != ids:
            wrong[rel] = (sorted(found), sorted(ids))
    assert wrong == {}


def test_ratchet_files_do_not_restate_the_rule() -> None:
    from scripts.checks.sloc import sloc_limits  # noqa: PLC0415
    from scripts.checks.typing import mypy_baseline  # noqa: PLC0415

    offenders = {}
    for rel in _files_to_ids():
        hits = _restating(_comment_lines((ROOT / rel).read_text(encoding="utf-8")))
        if hits:
            offenders[rel] = hits
    for name, header in (("sloc", sloc_limits._BUDGETS_HEADER), ("mypy", mypy_baseline._BASELINE_HEADER)):
        hits = _restating(header.splitlines())
        if hits:
            offenders[f"writer:{name}"] = hits
    assert offenders == {}
    text = (ROOT / "docs/contracts/contract-population.yaml").read_text(encoding="utf-8")
    mechanism = yaml.safe_load(text)["ratchet"]
    above = text.partition("\n  raise_mechanism:")[0].splitlines()[-1].strip()
    assert above == "# The row is docs/contracts/marker-grammar.yaml#ratchets row contract_population_pins."
    assert "Row contract_population_pins" in mechanism["raise_mechanism"]
    assert "inline" not in mechanism["raise_mechanism"]


def test_header_writers_emit_the_pointer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.checks.sloc import sloc_limits  # noqa: PLC0415
    from scripts.checks.typing import mypy_baseline  # noqa: PLC0415

    sloc_text = (ROOT / "ontheloop/checks/sloc_budgets.yaml").read_text(encoding="utf-8")
    assert sloc_text.startswith(sloc_limits._BUDGETS_HEADER)
    assert "ratchets row sloc_budgets" in sloc_limits._BUDGETS_HEADER
    mypy_text = (ROOT / "ontheloop/checks/mypy_baseline.yaml").read_text(encoding="utf-8")
    assert mypy_text.split("entries:\n")[0] + "entries:\n" == mypy_baseline._BASELINE_HEADER
    assert "ratchets row mypy_baseline" in mypy_baseline._BASELINE_HEADER
    (tmp_path / "ontheloop/checks").mkdir(parents=True)
    monkeypatch.setattr(sloc_limits._common, "ROOT", tmp_path)
    monkeypatch.setattr(sloc_limits, "iter_gated_py_files", lambda: iter(()))
    sloc_limits._update_sloc_budgets()
    written = (tmp_path / "ontheloop/checks/sloc_budgets.yaml").read_text(encoding="utf-8")
    assert written == sloc_limits._BUDGETS_HEADER + "budgets: {}\n"
    mypy_baseline._write_baseline(tmp_path / "mypy.yaml", {"a.py": 1})
    assert (tmp_path / "mypy.yaml").read_text(encoding="utf-8") == mypy_baseline._BASELINE_HEADER + "  a.py: 1\n"


def _docstring_nodes(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def _constants(paths: list[Path]) -> list[tuple[str, ast.Constant]]:
    found = []
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = _docstring_nodes(tree)
        found += [(path.name, n) for n in ast.walk(tree) if isinstance(n, ast.Constant) and id(n) not in skip]
    return found


def test_sloc_limit_is_written_once() -> None:
    paths = sorted((ROOT / "scripts/checks/sloc").glob("*.py")) + [ROOT / "scripts/checks/hygiene/derived_list_rank.py"]
    constants = _constants(paths)
    literals = [name for name, node in constants if node.value == 500 and not isinstance(node.value, (bool, float, str))]
    assert literals == ["limit.py"]
    assert [name for name, node in constants if isinstance(node.value, str) and "500" in node.value] == []


def test_coverage_default_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.checks.misc import coverage_baseline  # noqa: PLC0415

    monkeypatch.setattr(coverage_baseline, "DEFAULT_COVERAGE_PCT", 90.0)
    assert coverage_baseline.compare(95.0, "scripts/unlisted_for_ratchet_test.py", {}) is True
    assert coverage_baseline._SPEC.gates_new_entry(95.0) is False
    paths = [ROOT / "scripts/checks/misc/coverage_baseline.py", ROOT / "scripts/test_coverage_checker.py"]
    floats = [name for name, node in _constants(paths) if isinstance(node.value, float) and node.value == 100.0]
    assert floats == ["coverage_baseline.py"]
    assert [n.value for _, n in _constants(paths) if isinstance(n.value, str) and "expected 100" in n.value] == []


def test_mypy_default_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.checks.typing import mypy_baseline  # noqa: PLC0415

    monkeypatch.setattr(mypy_baseline, "DEFAULT_ERROR_COUNT", 2)
    failed: list[str] = []
    mypy_baseline.validate_mypy_ratchet(failed, measured={"scripts/unlisted_for_ratchet_test.py": 2})
    assert failed == []
    assert mypy_baseline._SPEC.gates_new_entry(2) is False
