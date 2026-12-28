from __future__ import annotations

import re

from scripts.checks import _common, registry
from scripts.checks._source_roots import python_files


@registry.register("validate_invariants", owner="platform")
def validate_invariants(failed: list[str]) -> None:
    """Check codebase-level invariants that guard known failure modes.

    Check 1 (@file gotcha): Scan scripts/ for direct agentic-CLI subprocess
    invocations that use '-p @file' without an inline instruction string --
    this causes agentic models to implement specs rather than plan against
    them (see '-p @file vs user message' gotcha).
    """
    print("\n=== Invariant checks ===")
    errors: list[str] = []

    # -----------------------------------------------------------------------
    # Check 1: @file without instruction in agentic-CLI subprocess calls
    # If any script constructs a '-p @file' invocation (without a preceding
    # instruction string), flag it.
    # -----------------------------------------------------------------------
    at_file_pattern = re.compile(r'"-p"\s*,\s*f?"@')
    scanned = python_files(_common.ROOT, skip=("src",))
    for py_file in scanned:
        content = py_file.read_text(encoding="utf-8")
        for m in at_file_pattern.finditer(content):
            line_num = content[: m.start()].count("\n") + 1
            rel = py_file.relative_to(_common.ROOT)
            errors.append(
                f"{rel}:{line_num}: '-p @file' used without instruction string -- see '-p @file vs user message' gotcha"
            )

    registry.examined(len(scanned), unit="scripts")
    if errors:
        print("Invariant check errors:")
        for e in errors:
            print(f"  - {e}")
        failed.append("Invariant checks")
    else:
        print("All invariant checks passed.")
