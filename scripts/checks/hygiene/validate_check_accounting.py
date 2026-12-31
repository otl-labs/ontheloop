"""Check-accounting declaration ratchet (Decision 170, rec-2915's structural-prevention half;
docs/contracts/check-accounting.yaml).

AST-scans every registered check's defining module for an examined()/skipped() declaration
(scripts.checks.registry's accounting API -- see that module's docstring). A check absent from
ontheloop/checks/accounting_baseline.yaml that declares nothing FAILS. The baseline is a ONE-TIME,
shrink-only grandfather roster with NO marker escape grammar (Decision 165). It is paid down: this
module's own frozen `_BASELINE_SEED`, the ceiling on what a roster may name, is empty, so any entry
FAILS and an absent roster reads as an empty one. The touch-it-fix-it obligation stays: editing a
baselined check's module without adopting the declaration in the same PR FAILS.

Filesystem-only and IN-PROCESS (Decision 153 fast-tier budget) except for two bounded git reads
the shrink-only comparison structurally requires: `_marker_guard.default_base_reader` (a single
`git show origin/main:<path>`, carrying the missing-base SKIP that baseline copies) and
`_common.get_changed_files()` for the touch-it-fix-it changed-file set. No subprocess fan-out,
no pytest spawn.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import yaml

from scripts.checks import _common, _marker_guard, registry
from scripts.checks._marker_guard_state_options import base_role_rel
from scripts.paths import contract_rel, role_rel

# The ratchet's frozen seed: the only names a roster may hold. It is empty, because every registered check declares, so
# neither this repository nor an adopter can exempt one by a config edit. Growing it takes a reviewed code change here
# (Decision 162 r3 / _R1_KNOWN_VIOLATORS precedent).
_BASELINE_SEED: frozenset[str] = frozenset()

_DECLARING_ATTRS = frozenset({"examined", "skipped"})


def _module_declares(source: str) -> bool:
    """True iff `source`'s AST contains any call to `.examined(...)`/`.skipped(...)` (an
    attribute call, the registry.examined()/registry.skipped() call shape) or a bare
    `examined(...)`/`skipped(...)` name call (a `from ... import examined, skipped` shape).
    Module-level: proves a declaration EXISTS somewhere in the module, not that every reachable
    exit path reaches one (see docs/contracts/check-accounting.yaml's ratchet_limitation)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in _DECLARING_ATTRS:
            return True
        if isinstance(func, ast.Name) and func.id in _DECLARING_ATTRS:
            return True
    return False


def _load_baseline_entries(text: str) -> list[str]:
    data = yaml.safe_load(text) or {}
    entries = data.get("entries") or []
    return [str(e) for e in entries]


def _check_module_rel_path(name: str) -> str | None:
    """Repo-relative posix path of `name`'s defining module, via registry.resolve() + inspect --
    the sanctioned public API (never reaching into registry._ALL_ENTRIES directly)."""
    try:
        fn = registry.resolve(name)
        source_file = inspect.getsourcefile(fn)
    except (registry.UnknownCheckError, TypeError, OSError):
        return None
    if source_file is None:
        return None
    try:
        return Path(source_file).resolve().relative_to(_common.ROOT).as_posix()
    except ValueError:
        return None


@registry.register("validate_check_accounting", owner="platform")
def validate_check_accounting(failed: list[str]) -> None:
    contract_name = contract_rel("check-accounting.yaml")
    baseline_rel = role_rel("check_accounting_baseline")
    print(f"\n=== Check-accounting declaration ratchet ({contract_name}) ===")
    violations: list[str] = []

    contract_path = _common.ROOT / contract_name
    try:
        contract_data = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        failed.append(f"Check-accounting ratchet: {contract_name}: {exc}")
        return
    declared_vocabulary = set(contract_data.get("status_vocabulary") or []) if isinstance(contract_data, dict) else set()
    if declared_vocabulary != registry.STATUS_VOCABULARY:
        violations.append(
            f"scripts.checks.registry.STATUS_VOCABULARY != {contract_name}'s status_vocabulary "
            f"(symmetric difference: {sorted(declared_vocabulary ^ registry.STATUS_VOCABULARY)})."
        )

    checks = registry.all_checks()
    module_rel_paths = {name: _check_module_rel_path(name) for name in checks}
    declares_by_module: dict[str, bool] = {}
    for rel_path in set(filter(None, module_rel_paths.values())):
        source = (_common.ROOT / rel_path).read_text(encoding="utf-8", errors="replace")
        declares_by_module[rel_path] = _module_declares(source)

    def _declares(name: str) -> bool:
        rel_path = module_rel_paths.get(name)
        return rel_path is not None and declares_by_module.get(rel_path, False)

    baseline_path = _common.ROOT / baseline_rel
    current_baseline_text = baseline_path.read_text(encoding="utf-8") if baseline_path.exists() else ""
    current_baseline = set(_load_baseline_entries(current_baseline_text))

    # (a) every registered check not baselined must declare.
    for name in sorted(checks):
        if name in current_baseline:
            continue
        if not _declares(name):
            violations.append(
                f"{name}: declares no examined()/skipped() outcome and is not in {baseline_rel} "
                "-- every new registered check must adopt the accounting declaration on introduction."
            )

    # (b) frozen-constant cross-check: a config-edit-alone growth is never admitted.
    unrecognized = current_baseline - _BASELINE_SEED
    if unrecognized:
        violations.append(
            f"{baseline_rel} carries {sorted(unrecognized)}, which is NOT in this guard's frozen "
            "_BASELINE_SEED constant -- the baseline is shrink-only with no config-edit-alone admission "
            "path; growing it requires editing _BASELINE_SEED in a reviewed code change."
        )

    # (c) shrink-only diff against the committed base -- SKIP loudly on a missing base.
    reader = _marker_guard.default_base_reader
    base_text = reader(base_role_rel("check_accounting_baseline", reader))
    if base_text is None:
        print(f"  SKIP: {baseline_rel} unreachable at origin/main (advisory locally, seeding-safe in CI).")
    else:
        base_baseline = set(_load_baseline_entries(base_text))
        grown = current_baseline - base_baseline
        if grown:
            violations.append(
                f"{baseline_rel} grew by {sorted(grown)} relative to origin/main -- the baseline is "
                "shrink-only (no marker escape, Decision 165); an entry may be removed, never (re-)added."
            )

    # (d) touch-it-fix-it: an edited baselined check that has not adopted the declaration fails.
    changed_files = set(_common.get_changed_files())
    for name in sorted(current_baseline & set(checks)):
        check_rel_path = module_rel_paths.get(name)
        if check_rel_path is not None and check_rel_path in changed_files and not _declares(name):
            violations.append(
                f"{name}: {check_rel_path} was edited on this branch but still declares no "
                "examined()/skipped() outcome (touch-it-fix-it) -- adopt the declaration in this "
                "PR, or leave the module unedited."
            )

    registry.examined(len(checks), unit="registered_checks")
    if violations:
        print("Check-accounting ratchet violations:")
        for v in violations:
            print(f"  - {v}")
        failed.append("Check-accounting declaration ratchet")
    else:
        print(f"  PASS: {len(checks)} registered check(s) scanned; {len(current_baseline)} baselined.")
