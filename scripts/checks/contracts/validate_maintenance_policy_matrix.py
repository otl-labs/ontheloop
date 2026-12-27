"""Maintenance policy matrix exhaustiveness gate (compaction-scope-policy-matrix, Decision 191).

The matrix (the field_semantics_static role file -> maintenance_policy) must declare
a cell for every (class, verb) pair, and any apply=false cell must carry a reason. Both universes
are DECLARED independently of the matrix itself:

  - class universe: every distinct write_mode value across the live field_semantics ops_tables
    registry (scripts/schema_to_field_semantics.py's generated projection, read via
    src.common.ducklake_scd2_schema.load_field_semantics) -- never the matrix's own top-level keys.
  - verb universe: src.common.ducklake_maintenance_scope.VERB_UNIVERSE, an explicit list -- never
    the matrix's own per-class keys.

A matrix that supplied its own universe from either source would be a blind oracle: it would be
trivially exhaustive against itself and could never fail -- exactly the failure mode this plan
exists to close.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from scripts.checks import _common, registry
from scripts.paths import PathRoleError, ProjectRootNotFound, resolve, role
from src.common.ducklake_maintenance_scope import VERB_UNIVERSE
from src.common.ducklake_maintenance_scope import class_universe as _scope_class_universe
from src.common.ducklake_partition_spec import ducklake_adapter

_SIDECAR_PATH: Path


def _lazy_attr(name: str) -> Path:
    if name == "_SIDECAR_PATH":
        return role("field_semantics_static", resolve(_common.ROOT))
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if not TYPE_CHECKING:
    __getattr__ = _lazy_attr


def _declared_class_universe() -> set[str]:
    """The live table-class universe: delegates to ducklake_maintenance_scope.class_universe over
    the live (generated) field_semantics registry -- ONE source of truth for the smoke_harness
    gating rule (declared only when field_semantics carries an adapters.ducklake.smoke_harness.tables block), still independent
    of the matrix's own keys."""
    from src.common.ducklake_scd2_schema import load_field_semantics

    semantics = load_field_semantics()
    return set(_scope_class_universe(semantics))


def _load_matrix(sidecar_path: Path) -> dict[str, Any]:
    doc = yaml.safe_load(sidecar_path.read_text(encoding="utf-8"))
    return ducklake_adapter(doc).get("maintenance_policy") or {}


@registry.register("validate_maintenance_policy_matrix", owner="platform")
def validate_maintenance_policy_matrix(
    failed: list[str],
    *,
    sidecar_path: Path | None = None,
    class_universe: set[str] | None = None,
    verb_universe: tuple[str, ...] | None = None,
) -> None:
    """Fail unless the sidecar's maintenance_policy matrix is exhaustive over the DECLARED class x
    verb universe, with a reason on every apply=false cell, and no cell for an undeclared class."""
    print("\n=== Maintenance policy matrix exhaustiveness (compaction-scope-policy-matrix) ===")
    classes = class_universe if class_universe is not None else _declared_class_universe()
    verbs = verb_universe if verb_universe is not None else VERB_UNIVERSE

    try:
        path = sidecar_path if sidecar_path is not None else sys.modules[__name__]._SIDECAR_PATH
        matrix = _load_matrix(path)
    except (PathRoleError, ProjectRootNotFound) as exc:
        failed.append(f"Maintenance policy matrix: could not resolve the field_semantics_static role: {exc}")
        return
    except OSError as exc:
        failed.append(f"Maintenance policy matrix: could not read {path}: {exc}")
        return

    violations: list[str] = []
    examined = 0

    for cls in matrix:
        if cls not in classes:
            violations.append(
                f"class {cls!r} appears in maintenance_policy but not in the declared class universe (unknown class)"
            )

    for cls in sorted(classes):
        cell_row = matrix.get(cls)
        if not isinstance(cell_row, dict):
            violations.append(f"class {cls!r}: no row in maintenance_policy")
            continue
        for verb in verbs:
            examined += 1
            cell = cell_row.get(verb)
            if not isinstance(cell, dict) or "apply" not in cell:
                violations.append(f"class {cls!r} verb {verb!r}: missing cell or missing 'apply'")
                continue
            if cell["apply"] is False and not cell.get("reason"):
                violations.append(f"class {cls!r} verb {verb!r}: apply=false but no 'reason'")

    registry.examined(examined, unit="matrix_cells")

    if violations:
        for v in violations:
            print(f"  FAIL: {v}")
        failed.append("Maintenance policy matrix exhaustiveness")
    else:
        print(f"  PASS: matrix exhaustive over {len(classes)} class(es) x {len(verbs)} verb(s).")
