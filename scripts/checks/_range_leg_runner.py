"""Stdlib-only per-commit leg runner for a batched full-tier range (rec-5987).

Run as a script from a temp copy (never from the leg tree it judges), with cwd and PYTHONPATH on a leg tree of one
commit, so the registry it imports is that commit's own. main(argv) is also callable in-process.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

_REQUIRED_API = ("resolve", "full_sequence", "outcome_scope", "pop_declaration", "pop_failure_detail")


def _declaration_json(declaration: object) -> dict[str, object] | None:
    if declaration is None:
        return None
    return {
        "kind": getattr(declaration, "kind", None),
        "count": getattr(declaration, "count", None),
        "unit": getattr(declaration, "unit", None),
        "reason": getattr(declaration, "reason", None),
    }


def _write(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _run_one(registry: object, name: str) -> dict[str, object]:
    failed: list[str] = []
    with registry.outcome_scope(name, kind="check"):  # type: ignore[attr-defined]
        try:
            registry.resolve(name)(failed)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 -- a raising check is one label; the next check still runs
            failed.append(f"raised: {type(exc).__name__}: {exc}")
    declaration = registry.pop_declaration()  # type: ignore[attr-defined]
    detail = registry.pop_failure_detail()  # type: ignore[attr-defined]
    return {
        "failed": list(failed),
        "declaration": _declaration_json(declaration),
        "failure_detail": None if detail is None else list(detail),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="_range_leg_runner")
    parser.add_argument("--out", required=True)
    parser.add_argument("--sha8", required=True)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    out = Path(args.out)
    try:
        registry = importlib.import_module("scripts.checks.registry")
        missing = [api for api in _REQUIRED_API if not hasattr(registry, api)]
        if missing:
            raise AttributeError(f"registry lacks {', '.join(missing)}")
        full_tier = {step.name for step in registry.full_sequence() if step.kind == "check"}
    except Exception as exc:  # noqa: BLE001 -- surfaced as the one setup error of this leg
        _write(out, {"__setup_error__": f"{type(exc).__name__}: {exc}"})
        return 0
    result: dict[str, object] = {}
    for name in args.names:
        if name not in full_tier:
            skip = {"kind": "skipped", "count": None, "unit": None, "reason": f"not registered at {args.sha8}"}
            result[name] = {"failed": [], "declaration": skip, "failure_detail": None}
            continue
        result[name] = _run_one(registry, name)
    _write(out, result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
