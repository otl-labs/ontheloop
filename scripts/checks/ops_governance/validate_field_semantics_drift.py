"""Field-semantics generator drift gate (T2.33) (Decision 104)."""

from __future__ import annotations

import sys

from scripts.checks import _common, registry
from scripts.paths import PathRoleError, ProjectRootNotFound, role_rel


@registry.register("validate_field_semantics_drift", owner="platform")
def validate_field_semantics_drift(failed: list[str]) -> None:
    """Fail-closed drift gate: regenerate field_semantics.yaml in-memory and byte-compare.

    If the committed file differs from what the generator would produce, appends a failure.
    NEVER auto-writes (Decision 55). Pure Python, sub-second -- eligible for both --pre
    and the full presubmit tier (adjacent to the CD.25 contract drift gate).

    Declares examined over the top-level sections of the regenerated document compared against the
    committed file (unit "sections"). An unreadable committed file or a raising generator declares
    nothing -- both are already failures.
    """
    print("\n=== Field semantics drift gate (T2.33) ===")

    root_str = str(_common.ROOT)
    injected = root_str not in sys.path
    if injected:
        sys.path.insert(0, root_str)

    try:
        import scripts.schema_to_field_semantics as _gen_mod

        try:
            output_path = _gen_mod._OUTPUT_PATH
            committed = output_path.read_text(encoding="utf-8")
        except (OSError, PathRoleError, ProjectRootNotFound) as exc:
            failed.append(f"Field semantics drift gate: cannot read the field_semantics role file: {exc}")
            return

        try:
            doc = _gen_mod.generate(include_prose=False)
            generated = _gen_mod._emit_yaml(doc)
        except Exception as exc:
            failed.append(f"Field semantics drift gate: generator raised: {exc}")
            return

        registry.examined(len(doc), unit="sections")

        if generated != committed:
            failed.append(
                f"Field semantics drift gate: {role_rel('field_semantics')} "
                "differs from generator output -- run: "
                "bin/venv-python -m scripts.schema_to_field_semantics (then commit the result). "
                "Do NOT hand-edit field_semantics.yaml (Decision 55)."
            )
            print("  FAIL: field_semantics.yaml has drifted from the generator output. Run the generator to regenerate.")
        else:
            print("  PASS: field_semantics.yaml matches generator output (no drift).")

    finally:
        if injected and root_str in sys.path:
            sys.path.remove(root_str)
