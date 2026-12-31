"""Entry point for the litellm run_persona backend: input JSON in, the result JSON alone on stdout, events to a file.

Usage: <python> [-I] scripts/run_persona.py --contract <path> --input <json path> --events <path> [--max-tokens N] [--role R]
A given --role (primary or warm_fetched_escape_hatch) starts the run on it and turns in-process fail-over off.
Exit 0: a result (success or failure value) was produced. 2: refused (no persona host started it) or unreadable
arguments. 4: the run aborted (transport outage or exception, tool_server_unavailable, tool_server_error).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp.client.stdio import StdioServerParameters

_ROOT = str(Path(__file__).resolve().parents[1])
_OWN = [_ROOT, str(Path(_ROOT, "packages/ontheloop-py/src"))]
sys.path[:0] = [entry for entry in _OWN if entry not in sys.path]

from scripts.llm import litellm_transport  # noqa: E402
from src.persona_backends import RunAborted, RunRefused, run_persona, write_atomic  # noqa: E402
from src.persona_backends.events import ContentLog, content_path  # noqa: E402

MCP_SERVER_MODULE = "scripts.agent_sdk.mcp_server"
HOST_MARKER = "PERSONA_HOST"  # set in docker/persona/Dockerfile; without a host nothing captures the run
TREES_ROOT = Path("/trees")
TREE_NAMES = ("head", "main")
_ENV_PREFIXES = ("AWS_", "DUCKLAKE_", "OTL_")
_ENV_NAMES = frozenset(
    {
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "https_proxy",
        "http_proxy",
        "no_proxy",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
    }
)


def server_env(environ: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in environ.items() if k.startswith(_ENV_PREFIXES) or k in _ENV_NAMES}


def server_parameters(environ: Mapping[str, str] = os.environ) -> StdioServerParameters:
    from mcp.client.stdio import StdioServerParameters  # noqa: PLC0415 -- lazy: a run without warehouse_read loads no mcp

    return StdioServerParameters(command=sys.executable, args=["-m", MCP_SERVER_MODULE], cwd=_ROOT, env=server_env(environ))


def mounted_trees() -> dict[str, Path]:
    return {name: TREES_ROOT / name for name in TREE_NAMES if (TREES_ROOT / name).is_dir()}


async def _transport(*args: Any, **kwargs: Any) -> Any:
    return await litellm_transport.acomplete(*args, **kwargs)


class _EventsFile:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.head: dict[str, Any] | None = None
        self.turns: list[dict[str, Any]] = []
        self.end: dict[str, Any] | None = None

    def __call__(self, record: dict[str, Any]) -> None:
        if "schema" in record:
            self.head = record
        elif "turns_used" in record:
            self.end = record
        else:
            self.turns.append(record)
        if self.head is not None:
            write_atomic(self.path, self.head, self.turns, self.end)


def main(argv: list[str] | None = None) -> int:
    if not os.environ.get(HOST_MARKER):
        print("refused: no persona host started this run; use python -m scripts.personas.local_run", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog="run_persona")
    parser.add_argument("--contract", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--events", required=True, type=Path)
    parser.add_argument("--max-tokens", type=int, default=32000)
    parser.add_argument("--role", default=None)
    args = parser.parse_args(argv)
    try:
        materialised = json.loads(args.input.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"unreadable input: {exc}", file=sys.stderr)
        return 2
    if not isinstance(materialised, dict):
        print("unreadable input: not a JSON object", file=sys.stderr)
        return 2
    sink = _EventsFile(args.events)
    content = ContentLog(content_path(args.events))
    try:
        with contextlib.redirect_stdout(sys.stderr):  # litellm prints a help banner to stdout on every failed call
            result, _ = asyncio.run(
                run_persona(
                    args.contract,
                    materialised,
                    None,
                    "litellm",
                    transport=_transport,
                    on_event=sink,
                    max_tokens=args.max_tokens,
                    mcp_server=server_parameters,
                    role=args.role,
                    trees=mounted_trees() or None,
                    on_message=content.append,
                )
            )
    except RunRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except RunAborted as exc:
        print(json.dumps({"error": exc.kind}), file=sys.stderr)
        return 4
    finally:
        content.close()
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
