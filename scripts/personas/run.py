"""The one entry point the verdict workflow calls, as `python3 -I <main>/scripts/personas/run.py <verb>`.

The main checkout's root is derived from this file's own path, never the cwd, and goes first on sys.path, with that
checkout's ontheloop package right after it (-I ignores PYTHONPATH, and the verdict jobs install no package); any sys.path
entry that resolves inside $PERSONA_SNAPSHOT (the untrusted head tree) refuses the run before any other import.
Stdlib only at import. main() also pins OTL_PROJECT_ROOT to that root before the verb import, so every verb that
reaches scripts.checks._common.ROOT resolves the main checkout, never the job's working directory or an inherited
value.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERBS = {
    "resolve": "resolve_pr",
    "route": "route",
    "fetch": "snapshot",
    "materialise": "materialise",
    "review-context": "review_context",
    "persona-request": "keyed_run:request_main",
    "persona-record": "transcript_stage:record_main",
    "keyed-sequence": "keyed_sequence",
    "work-out": "post_verdict",
    "gate": "gate_check",
    "post": "verdict_poster",
    "override-render": "override",
    "wake": "wake",
    "egress-probe": "egress_probe",
    "egress-self-check": "egress_self_check",
    "egress-control": "egress_control",
    "egress-floor": "egress_floor",
    "egress-floor-container": "egress_floor_container",
    "egress-container-request": "egress_container_control:request_main",
    "egress-container-control": "egress_container_control",
    "egress-revert-drill": "egress_revert_drill",
    "egress-revert-drill-control": "egress_revert_drill_control",
    "egress-fail-closed": "egress_fail_closed",
    "egress-fail-closed-verdict": "egress_fail_closed_verdict",
    "inference-smoke": "inference_smoke",
    "key-refusal": "key_refusal",
}
EXIT_SNAPSHOT_ON_PATH = 3


def snapshot_on_path(entries: Iterable[str], snapshot: str | None) -> str | None:
    if not snapshot:
        return None
    root = Path(snapshot).resolve()
    for entry in entries:
        resolved = Path(entry or ".").resolve()
        if resolved == root or root in resolved.parents:
            return entry
    return None


def main(argv: Sequence[str]) -> int:
    if len(argv) != 1 or argv[0] not in VERBS:
        print(f"usage: run.py {{{'|'.join(VERBS)}}}", file=sys.stderr)
        return 2
    root = str(ROOT)
    own = [root, str(ROOT / "packages/ontheloop-py/src")]
    sys.path[:] = own + [entry for entry in sys.path if entry not in own]
    offender = snapshot_on_path(sys.path, os.environ.get("PERSONA_SNAPSHOT"))
    if offender is not None:
        print(f"PERSONA_SNAPSHOT_ON_PATH {offender}", file=sys.stderr)
        return EXIT_SNAPSHOT_ON_PATH
    os.environ["OTL_PROJECT_ROOT"] = root
    name, _, function = VERBS[argv[0]].partition(":")
    module = importlib.import_module(f"scripts.personas.{name}")
    return int(getattr(module, function or "main")([]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
