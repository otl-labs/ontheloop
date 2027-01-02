"""Whole-repo per-file SLOC budget ratchet (Decision 43/102/130)."""

from __future__ import annotations

from scripts.checks import _common, registry
from scripts.checks.sloc._shared import _SLOC_LIMIT as SLOC_LIMIT
from scripts.checks.sloc._shared import _WAIVER_PATTERN, iter_gated_py_files
from scripts.paths import role_rel

_BUDGETS_HEADER = (
    "# SLOC budget registry (Decision 102, amends Decision 43; whole-repo per Decision 130).\n"
    "# Each entry pins a whole-repo Python file (any hand-authored directory) to its SLOC budget.\n"
    "# `validate --update-sloc-budgets` only lowers; it never seeds a newly-oversized file (decompose it, or register it\n"
    "# deliberately with a raise-approved marker).\n"
    "# Ratchet rule: docs/contracts/marker-grammar.yaml#ratchets row sloc_budgets\n"
)


def _load_sloc_budgets() -> dict[str, int]:
    """Load ontheloop/checks/sloc_budgets.yaml; return {} if absent or empty."""
    import yaml as _yaml  # noqa: PLC0415

    budget_path = _common.ROOT / role_rel("sloc_budgets")
    if not budget_path.exists():
        return {}
    data = _yaml.safe_load(budget_path.read_text(encoding="utf-8")) or {}
    return {k: int(v) for k, v in (data.get("budgets") or {}).items()}


def _update_sloc_budgets() -> None:
    """Regenerate ontheloop/checks/sloc_budgets.yaml with a downward-only ratchet.

    - Lowers any registered budget whose file shrank (never below its current SLOC).
    - Drops registered files now at or under the SLOC limit, or deleted.
    - Never raises an existing budget.
    - Does NOT seed newly-oversized (currently-unregistered) files (Decision 128 / B2 --
      forces a deliberate `# raise-approved: dec-NNN` registration or a decompose instead of a
      frictionless one-command auto-seed; validate_sloc_limits fails such a file until then).
    """
    import yaml as _yaml  # noqa: PLC0415

    existing = _load_sloc_budgets()
    current_sloc: dict[str, int] = {}

    for py_file in iter_gated_py_files():
        content = py_file.read_text(encoding="utf-8", errors="replace")
        lines = content.splitlines()
        sloc = len([ln for ln in lines if ln.strip() and not ln.strip().startswith("#")])
        rel = str(py_file.relative_to(_common.ROOT)).replace("\\", "/")
        current_sloc[rel] = sloc

    new_budgets: dict[str, int] = {}
    for rel, budget in existing.items():
        measured = current_sloc.get(rel)
        if measured is None or measured <= SLOC_LIMIT:
            continue  # deleted, or shrank to the limit -- drop from the registry
        new_budgets[rel] = min(measured, budget)

    lowered = sorted(k for k in new_budgets if new_budgets[k] < existing[k])
    dropped = sorted(k for k in existing if k not in new_budgets)

    header = _BUDGETS_HEADER

    yaml_body = _yaml.safe_dump({"budgets": new_budgets}, default_flow_style=False, sort_keys=True)

    budget_path = _common.ROOT / role_rel("sloc_budgets")
    budget_path.write_text(header + yaml_body, encoding="utf-8")

    print(f"SLOC budgets updated: {len(lowered)} lowered, {len(dropped)} dropped (no auto-seed; Decision 128).")
    if lowered:
        for k in lowered:
            print(f"  v {k}: {existing[k]} -> {new_budgets[k]}")
    if dropped:
        for k in dropped:
            print(f"  - {k} (now <={SLOC_LIMIT} or deleted)")


_DECOMPOSE_FIRST_TEXT = (
    "Decision 128: decompose into a facade package first (an __init__.py facade re-exporting the public surface, "
    f"cohesive submodules each under budget). Why: code files have at most {SLOC_LIMIT} lines of code, so agents can read any "
    "of them whole and no system is needed to pick out the relevant parts. Reconsider once agents can do that by "
    "themselves, and maintaining the limit becomes a disproportionate overhead. "
    "A raise is a deliberate hand edit of ontheloop/checks/sloc_budgets.yaml carrying an inline `# raise-approved: dec-NNN "
    "<reason>` marker whose cited Decision authorises the entry (Decision 165; see docs/contracts/marker-grammar.yaml)."
)


@registry.register("validate_sloc_limits", owner="platform")
def validate_sloc_limits(failed: list[str]) -> None:
    """Enforce Decision 43/102/130: whole-repo per-file SLOC budget ratchet."""
    print("\n=== SLOC limits (Decision 43) ===")
    budgets = _load_sloc_budgets()
    errors: list[str] = []
    advisories: list[str] = []
    scanned = 0

    for py_file in iter_gated_py_files():
        scanned += 1
        content = py_file.read_text(encoding="utf-8", errors="replace")
        lines = content.splitlines()
        sloc = len([ln for ln in lines if ln.strip() and not ln.strip().startswith("#")])
        header = "\n".join(lines[:10])
        has_waiver = bool(_WAIVER_PATTERN.search(header))
        rel = str(py_file.relative_to(_common.ROOT)).replace("\\", "/")

        if sloc <= SLOC_LIMIT:
            if has_waiver:
                advisories.append(
                    f"{rel}: stale SLOC waiver (<={SLOC_LIMIT} SLOC); "
                    "the comment may still be needed for the CC gate -- verify before removing."
                )
            continue

        if rel in budgets:
            budget = budgets[rel]
            if sloc > budget:
                errors.append(f"{rel}: {sloc} SLOC exceeds budget {budget}. {_DECOMPOSE_FIRST_TEXT}")
            elif sloc < budget:
                advisories.append(
                    f"{rel}: {sloc} SLOC below budget {budget}; run `validate --update-sloc-budgets` to ratchet down."
                )
        else:
            errors.append(
                f"{rel}: {sloc} SLOC exceeds limit {SLOC_LIMIT} and is not registered in ontheloop/checks/sloc_budgets.yaml. "
                f"{_DECOMPOSE_FIRST_TEXT} "
                f"A bare '# complexity-waiver: decision-43' no longer authorises unbounded SLOC."
            )

    if advisories:
        print("SLOC advisories (non-blocking):")
        for a in advisories:
            print(f"  ~ {a}")

    if errors:
        print("SLOC limit violations:")
        for e in errors:
            print(f"  - {e}")
        failed.append("SLOC limits (Decision 43)")
    else:
        print("All files within SLOC budgets.")

    registry.examined(scanned, unit="gated_python_files")
# timing trial, never merged
