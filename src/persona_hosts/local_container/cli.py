"""Run one persona image locally and write the result, the events file and the host-run sidecar side by side.

Usage: main([...]), called by scripts.personas.local_run, the one command that runs a persona here and delivers its telemetry:
       --image REF --persona ID --input PATH --out DIR --project-ref REF --agent KEY [--key-variable V]
       [--base-url-variable V] [--network N] [--timeout S] [--role ROLE] [--tree NAME=PATH]...
Exit: the container's own exit code once DIR is written. 2: refused before the run (non-empty DIR, unreadable input,
bad sidecar or variable arguments), nothing written. 3: the run could not complete (docker unreachable, timeout),
nothing written. The CLI's exit 2 and 3 are told apart from a container's by whether DIR was written.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from src.persona_hosts.local_container.adapter import run_image


def _read_input(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _trees(specs: list[str]) -> dict[str, str] | None:
    trees: dict[str, str] = {}
    for spec in specs:
        name, _, path = spec.partition("=")
        if name not in ("head", "main") or name in trees:
            print(f"refused: --tree name {name!r} is not head or main, or is repeated", file=sys.stderr)
            return None
        if not path or ":" in path or "," in path or not Path(path).is_dir():
            print(f"refused: --tree {name} path {path!r} is not an existing directory without ':' or ','", file=sys.stderr)
            return None
        trees[name] = str(Path(path).resolve())
    return trees


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="local_container.cli")
    parser.add_argument("--image", required=True)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--project-ref", required=True)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--key-variable", default=None)
    parser.add_argument("--base-url-variable", default=None)
    parser.add_argument("--network", default="bridge")
    parser.add_argument("--timeout", type=int, default=3700)
    parser.add_argument("--role", default=None)
    parser.add_argument("--tree", action="append", default=[], metavar="NAME=PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    trees = _trees(args.tree)
    if trees is None:
        return 2
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        print(f"refused: {args.out} is not an empty directory", file=sys.stderr)
        return 2
    payload = _read_input(args.input)
    if payload is None:
        print(f"refused: unreadable input {args.input}", file=sys.stderr)
        return 2
    try:
        run = run_image(
            args.image,
            args.persona,
            payload,
            key_variable=args.key_variable,
            base_url_variable=args.base_url_variable,
            network=args.network,
            timeout_s=args.timeout,
            project_ref=args.project_ref,
            agent=args.agent,
            role=args.role,
            trees=trees or None,
        )
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"run failed: {exc}", file=sys.stderr)
        return 3
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "result.json").write_text(json.dumps(run.result, sort_keys=True) + "\n", encoding="utf-8")
    (args.out / "events.json").write_text(json.dumps(run.events, sort_keys=True) + "\n", encoding="utf-8")
    (args.out / "host_run.json").write_bytes(run.host_run or b"")
    if run.content is not None:
        (args.out / "content.jsonl").write_text(run.content, encoding="utf-8")
    (args.out / "content_status.txt").write_text(run.content_status + "\n", encoding="utf-8")
    if run.stderr:
        print(run.stderr, file=sys.stderr, end="")
    return run.exit_code


if __name__ == "__main__":
    print("refused: run scripts.personas.local_run, which delivers the run's telemetry", file=sys.stderr)
    sys.exit(2)
