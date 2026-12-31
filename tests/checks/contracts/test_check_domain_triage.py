"""Acceptance tests for rec-6020 (PLAN-check-domain-triage): reasons for scripts/checks repository_only overrides."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_table
from scripts.checks.contracts import validate_release_classification as mod

PREFIX = "scripts/checks/"
CE_BUCKETS = ("core_engine", "optional_profile")
PRE_EXISTING_EDGES = {
    ("scripts/checks/_scaffolding.py", "scripts/checks/_terraform.py"),
    ("scripts/checks/contracts/validate_project_configuration.py", "scripts/checks/contracts/_path_roles.py"),
    ("scripts/checks/registry.py", "scripts/checks/ci_guards/_manifest.py"),
    ("scripts/checks/registry.py", "scripts/checks/executor/_manifest.py"),
    ("scripts/checks/registry.py", "scripts/checks/iam_tf/_manifest.py"),
    ("scripts/checks/registry.py", "scripts/checks/lambda_pkg/_manifest.py"),
    ("scripts/ci_rca/coverage.py", "scripts/checks/ci_guards/_workflow_shell_bodies.py"),
    ("scripts/ci_rca/coverage.py", "scripts/checks/ci_guards/validate_workflow_dependency_install.py"),
}


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached"], capture_output=True, check=True, cwd=_common.ROOT)
    return [p for p in out.stdout.decode().split("\0") if p]


def test_reclassified_check_modules_carry_a_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    table = release_table.load()
    reasons = {k: r.reason for k, r in {**table.directories, **table.files}.items() if r.reason is not None}
    bases = table.data["reason_bases"]
    overrides = [k for k in mod._overrides(table) if k.startswith(PREFIX)]
    assert overrides
    for key in overrides:
        entry = reasons.get(key)
        assert entry is not None, key
        assert entry["repository_only"] in bases and entry["why"].strip(), key
    failed: list[str] = []
    mod.validate_release_classification(failed, paths=_tracked())
    assert failed == []
    victim = next(k for k in overrides if "until" not in reasons[k])
    text = (_common.ROOT / release_table.ROWS_REL).read_text(encoding="utf-8")
    row = f"  {victim}: {{repository_only:"
    lines = text.split("\n")
    assert sum(ln.startswith(row) for ln in lines) == 1
    kept = [f"  {victim}: repository_only" if ln.startswith(row) else ln for ln in lines]
    removed: list[str] = []
    contract, rows = tmp_path / release_table.CONTRACT_REL, tmp_path / release_table.ROWS_REL
    for target, body in (
        (contract, (_common.ROOT / release_table.CONTRACT_REL).read_text(encoding="utf-8")),
        (rows, "\n".join(kept)),
    ):
        target.parent.mkdir(parents=True)
        target.write_text(body, encoding="utf-8")
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: None)
    mod.validate_release_classification(removed, contract_path=contract, paths=_tracked())
    assert len(removed) == 1 and victim in removed[0]


def _imports(path: str, source: str) -> set[str]:
    parts = path[:-3].split("/")
    package = parts[:-1]
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            # level 1 is the importing package itself, each further dot climbs one package
            base = package[: len(package) - node.level + 1] if node.level else []
            module = ".".join([*base, *(node.module.split(".") if node.module else [])])
            found.add(module)
            found |= {f"{module}.{a.name}" for a in node.names}
    return found


def _is_shipping(table: release_table.Table, path: str) -> bool:
    row = table.resolve(path)
    if row is None:
        return False
    if row.kind == "bucket":
        return row.bucket in CE_BUCKETS
    names = row.parts if row.kind == "split" else (row.bucket,)
    return any(n in CE_BUCKETS for n in names)


def test_triage_adds_no_shipped_import_of_a_repository_only_check() -> None:
    table = release_table.load()
    modules = [p for p in _tracked() if p.endswith(".py")]
    by_module = {p[:-3].replace("/", "."): p for p in modules}
    edges: set[tuple[str, str]] = set()
    for path in modules:
        if path.startswith("tests/") or not _is_shipping(table, path):
            continue
        for name in _imports(path, (_common.ROOT / path).read_text(encoding="utf-8")):
            target = by_module.get(name) or by_module.get(f"{name}.__init__")
            if target and target.startswith(PREFIX):
                row = table.resolve(target)
                if row is not None and row.kind == "bucket" and row.bucket == "repository_only":
                    edges.add((path, target))
    new = sorted(edges - PRE_EXISTING_EDGES)
    assert not new, f"new shipped -> repository_only edge(s): {new}"
