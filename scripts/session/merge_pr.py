"""The sanctioned shell merge: run the unchanged merge gate on the MCP-shaped payload, then send the REST call.

Usage: bin/venv-python -m scripts.session.merge_pr --pr N --sha <40-hex PR head> [--message TEXT | --message-file PATH]
[--auto]. Fails closed (Decision 264 cl.3): nothing is sent unless .claude/hooks/merge_gate.sh exits 0.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import urlparse

from scripts.paths import current
from scripts.paths.roots import ProjectRootNotFound

_SCP = re.compile(r"^[^/@:]+@[^:/]+:(.+)$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_USAGE = (
    "usage: merge_pr --pr N --sha <40-hex PR head> [--message TEXT | --message-file PATH] [--auto] (--auto takes no message)"
)
_SHIM_TIMEOUT = 120.0

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class _Usage(Exception):
    pass


def parse_origin(url: str) -> tuple[str, str] | None:
    url = url.strip()
    if not url:
        return None
    if "://" in url:
        path = urlparse(url).path
    else:
        match = _SCP.match(url)
        if not match:
            return None
        path = match.group(1)
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[-2], parts[-1]
    repo = repo[:-4] if repo.endswith(".git") else repo
    return (owner, repo) if owner and repo else None


def _origin(root: Path) -> tuple[str, str]:
    result = subprocess.run(
        ["git", "-C", str(root), "config", "--get", "remote.origin.url"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    parsed = parse_origin(result.stdout) if result.returncode == 0 else None
    if parsed is None:
        raise _Usage("unparseable remote.origin.url")
    return parsed


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    class _Parser(argparse.ArgumentParser):
        def error(self, message: str) -> None:  # type: ignore[override]
            raise _Usage(message)

    parser = _Parser(add_help=False)
    parser.add_argument("--pr", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--message")
    parser.add_argument("--message-file")
    parser.add_argument("--auto", action="store_true")
    args = parser.parse_args(list(argv))
    if not args.pr.isdigit() or int(args.pr) < 1:
        raise _Usage("--pr must be a positive integer")
    if not _SHA.match(args.sha):
        raise _Usage("--sha must be 40 lowercase hex characters")
    if args.message is not None and args.message_file is not None:
        raise _Usage("--message and --message-file are exclusive")
    if args.auto and (args.message is not None or args.message_file is not None):
        raise _Usage("--auto takes no message")
    if args.message_file is not None:
        try:
            args.message = Path(args.message_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise _Usage(f"unreadable message file: {exc}") from exc
    return args


def _run_gh(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(argv), capture_output=True, text=True, encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None, runner: Runner | None = None) -> int:
    try:
        args = _parse(sys.argv[1:] if argv is None else argv)
        paths = current()
        declared = os.environ.get("CLAUDE_PROJECT_DIR")
        if declared and Path(declared).resolve() != paths.project_root.resolve():
            raise _Usage(f"CLAUDE_PROJECT_DIR {declared} differs from the project root {paths.project_root}")
        owner, repo = _origin(paths.project_root)
    except (_Usage, ProjectRootNotFound) as exc:
        print(f"merge_pr: {exc}\n{_USAGE}", file=sys.stderr)
        return 2
    shim = paths.project_root / ".claude" / "hooks" / "merge_gate.sh"
    number = int(args.pr)
    tool_input: dict[str, object] = {
        "owner": owner,
        "repo": repo,
        "pullNumber": number,
        "expectedHeadSha": args.sha,
        "merge_method": "squash",
    }
    if args.message is not None and not args.auto:
        tool_input["commit_message"] = args.message
    tool = "mcp__github__enable_pr_auto_merge" if args.auto else "mcp__github__merge_pull_request"
    payload = json.dumps({"tool_name": tool, "tool_input": tool_input})
    try:
        gate = subprocess.run(
            ["bash", str(shim)],
            input=payload,
            env={**os.environ, "CLAUDE_PROJECT_DIR": os.environ.get("CLAUDE_PROJECT_DIR") or str(paths.project_root)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_SHIM_TIMEOUT,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        print(f"merge_pr: merge gate unavailable ({type(exc).__name__}); nothing sent", file=sys.stderr)
        return 2
    if gate.returncode != 0:
        sys.stderr.write(gate.stderr)
        print("merge_pr: the merge gate refused; nothing sent", file=sys.stderr)
        return 2
    base = f"repos/{owner}/{repo}/pulls/{number}"
    if args.auto:
        cmd = ["gh", "api", "-X", "PUT", f"{base}/ccr/auto_merge", "-f", "merge_method=squash"]
    else:
        cmd = ["gh", "api", "-X", "PUT", f"{base}/merge", "-f", f"sha={args.sha}", "-f", "merge_method=squash"]
        if args.message is not None:
            cmd += ["-f", f"commit_message={args.message}"]
    done = (runner or _run_gh)(cmd)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
