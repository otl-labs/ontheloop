#!/usr/bin/env python3
"""PreToolUse adapter for the merge_pull_request seam (Decision 203 hook-adapter pattern; Decision on merge overlap).

GitHub-specific plumbing only: repository identity, PR resolution, fetch, anonymous public REST reads. The first
predicate is scripts.session.merge_overlap (refs only). The second, scripts.session.session_trailer.gate_denial,
requires a merge_pull_request commit_message's Claude-Session trailer keys to equal the PR branch commits' (rec-5004).
The third, scripts.session.merge_checks (rec-4080, Decision 264), requires every required check's newest GitHub
Actions run to have succeeded on the exact head, under one 40 s deadline (rec-4891). The persona leg (T4.32 c5,
Decision 264 cl.4-5) adds each persona-verdict/<persona> check that an actions gates.<persona>.verdict_source row on
origin/main selects for the PR's class to that required set, and refuses an agent merge that returns a row from actions
to in_session. A persona-named check counts only from the verdict GitHub App that gates.verdict_app.app_id names on
origin/main (rec-5241, Decision 271), and an agent merge changing that row is refused. Later predicates (rec-4755,
rec-4451) extend this seam.
Fails closed: exit 2 on overlap, an attribution mismatch, a red or unknown check, an unavailable verdict, a failed
fetch, a spent deadline, malformed input. No override exists.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote, urlparse

if TYPE_CHECKING:
    from scripts.session import merge_checks

_TOOL = re.compile(r"^mcp__github(-full)?__(merge_pull_request|enable_pr_auto_merge)$")
_SHA = re.compile(r"^[0-9a-fA-F]{4,40}$")
_SCP = re.compile(r"^[^/@:]+@[^:/]+:(.+)$")
_BUDGET = 40.0
_CLEANUP_RESERVE = 2.0
_GIT_CAP = 25.0
_GET_CAP = 4.0
_BODY_CAP = 1 << 20
_FULL_PAGE = 100
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_clock = time.monotonic
_urlopen = urllib.request.urlopen

_OVERLAP_MSG = (
    "merge-gate: overlap: OVERLAP: main changed {files} since this PR's base {base} ({behind} commits behind). "
    "Update the branch (mcp__github__update_pull_request_branch), `git pull --ff-only` the updated head so premerge "
    "and expectedHeadSha name it, wait for the CI-green wake on the new head (subscribe_pr_activity, never poll), then "
    "merge; if the update reports a conflict, rebase locally with scripts.session.rebase_resolve per git-ops "
    "commit_flow_time."
)


class _Unavailable(Exception):
    pass


class _Deadline:
    def __init__(self, seconds: float = _BUDGET) -> None:
        self.end = _clock() + seconds

    def left(self, step: str) -> float:
        remaining = self.end - _clock()
        if remaining <= 0:
            raise _Unavailable(f"deadline spent ({step})")
        return remaining


def _deny(reason: str) -> int:
    sys.stderr.write(f"merge-gate: {reason}\n")
    return 2


def _exec(cmd: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _git(root: Path, *args: str, dl: _Deadline, step: str = "git") -> subprocess.CompletedProcess[str]:
    return _exec(["git", *args], root, min(_GIT_CAP, dl.left(step)))


def _cleanup(root: Path, number: int) -> None:
    try:
        _exec(["git", "update-ref", "-d", f"refs/merge-overlap/pr/{number}"], root, _CLEANUP_RESERVE)
    except (OSError, subprocess.SubprocessError):
        pass


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def _engine_root() -> Path:
    root = _project_dir()
    if root is None:
        raise _Unavailable("CLAUDE_PROJECT_DIR is unset or not an absolute path")
    own = [str(root), str(root / "packages/ontheloop-py/src")]
    sys.path[:] = own + [entry for entry in sys.path if entry not in own]
    return root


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


def _pull_number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and value > 0:
        return value
    return None


def _fetch(root: Path, number: int, dl: _Deadline, *extra: str) -> subprocess.CompletedProcess[str]:
    return _git(
        root,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        *extra,
        "origin",
        "+refs/heads/main:refs/remotes/origin/main",
        f"+refs/pull/{number}/head:refs/merge-overlap/pr/{number}",
        dl=dl,
        step="fetch",
    )


def _required(rules: object) -> set[str] | None:
    if not isinstance(rules, list):
        raise _Unavailable("rules/branches/main did not return a list")
    if len(rules) >= _FULL_PAGE:
        raise _Unavailable("rules/branches/main read is partial (a full page of rules)")
    found: set[str] | None = None
    for rule in rules:
        if isinstance(rule, dict) and rule.get("type") == "required_status_checks":
            found = found if found is not None else set()
            params = rule.get("parameters")
            for check in (params.get("required_status_checks") or []) if isinstance(params, dict) else []:
                if isinstance(check, dict) and isinstance(check.get("context"), str):
                    found.add(check["context"])
    return found


def _origin_api(root: Path, owner: str, repo: str, dl: _Deadline) -> tuple[str, str]:
    out = _git(root, "ls-remote", "--get-url", "origin", dl=dl, step="origin url")
    url = out.stdout.strip()
    if out.returncode != 0 or not url:
        raise _Unavailable("origin's resolved fetch URL could not be read")
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https"):
        return "https", f"https://api.github.com/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
    if parsed.scheme == "file":
        return "file", unquote(parsed.path)
    raise _Unavailable(f"origin scheme {parsed.scheme or 'none'!r} is neither http(s) nor file")


def _get_json(api: tuple[str, str], rel: str, label: str, dl: _Deadline) -> object:
    mode, base = api
    if mode == "file":
        seam = {"rules": "rules-branches-main.json"}.get(label, rel)
        try:
            return json.loads((Path(base) / "merge-gate-api" / seam).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise _Unavailable(f"{label} read failed: {exc}") from exc
    url = f"{base}/{rel}"
    get_end = min(_clock() + _GET_CAP, dl.end)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "merge-gate"})
    try:
        with _urlopen(req, timeout=min(_GET_CAP, dl.left(label))) as resp:
            if getattr(resp, "status", 200) != 200:
                raise _Unavailable(f"{label} ({rel}) answered {resp.status}")
            body = b""
            while True:
                if _clock() >= get_end:
                    raise _Unavailable(f"deadline spent ({label} body)")
                chunk = resp.read(65536)
                if not chunk:
                    break
                body += chunk
                if len(body) > _BODY_CAP:
                    raise _Unavailable(f"{label} ({rel}) body exceeds 1 MiB")
    except urllib.error.HTTPError as exc:
        raise _Unavailable(f"{label} ({rel}) answered {exc.code}") from exc
    except (urllib.error.URLError, http.client.HTTPException, socket.timeout, OSError) as exc:
        raise _Unavailable(f"{label} ({rel}) read failed: {exc}") from exc
    try:
        return json.loads(body)
    except ValueError as exc:
        raise _Unavailable(f"{label} ({rel}) returned unparseable JSON") from exc


def _checks_verdict(
    root: Path,
    owner: str,
    repo: str,
    sha: str,
    dl: _Deadline,
    extra: Sequence[str] = (),
    *,
    app: int | None | str = None,
) -> merge_checks.Verdict:
    from scripts.session import merge_checks  # noqa: PLC0415

    try:
        api = _origin_api(root, owner, repo, dl)
        required = _required(_get_json(api, "rules/branches/main?per_page=100", "rules", dl))
        pins: dict[str, int | None] | None = None
        if required is not None:
            required = required | set(extra)
            if isinstance(app, str):
                if merge_checks.persona_pins(required, None):
                    raise _Unavailable(f"{merge_checks.VERDICT_APP_ROW} on origin/main does not read: {app}")
            else:
                pins = merge_checks.persona_pins(required, app)
        rel = f"commits/{sha}/check-runs?per_page=100&filter=all"
        body = _get_json(api, rel if api[0] == "https" else f"check-runs/{sha}.json", "check-runs", dl)
        if not isinstance(body, dict) or not isinstance(body.get("check_runs"), list):
            raise _Unavailable("check-runs answer has no check_runs list")
        runs = [r for r in body["check_runs"] if isinstance(r, dict)]
        total = body.get("total_count")
        return merge_checks.verdict(required, runs, total if isinstance(total, int) else None, pins=pins)
    except _Unavailable as exc:
        return merge_checks.Verdict(merge_checks.UNAVAILABLE, (str(exc),))
    except (OSError, subprocess.SubprocessError) as exc:
        return merge_checks.Verdict(merge_checks.UNAVAILABLE, (f"read failed: {exc}",))


def read_checks_verdict(
    root: Path, owner: str, repo: str, sha: str, seconds: float = 10.0, *, extra: Sequence[str] = ()
) -> merge_checks.Verdict:
    return _checks_verdict(root, owner, repo, sha, _Deadline(seconds), extra)


_FALLBACK = (
    " (gates.{persona}.verdict_source reads actions on origin/main; if that persona's Actions lane is down, a PR "
    "returning the row to in_session is the fallback, merged by the operator)"
)


def _with_fallback(reason: str, extra: Sequence[str]) -> str:
    for name in extra:
        if reason.startswith(f"{name} ") and "/" in name:
            return reason + _FALLBACK.format(persona=name.split("/", 1)[1])
    return reason


_GATE_WAIT = (
    " (the head's persona runs have not finished: wait for the persona-verdict wake and retry. If the run ended without "
    "posting the gate, re-run the head's persona-verdict run; a head whose CI run was cancelled needs a new push instead. "
    "While the lane is down the operator merges: this head, or the change setting gates.<persona>.advisory_runs to "
    "disabled, which waits on the same lane)"
)


def _gate_waiting(reason: str) -> bool:
    from scripts.session import merge_checks  # noqa: PLC0415

    return reason.startswith((f"{merge_checks.GATE_CHECK} has no run ", f"{merge_checks.GATE_CHECK} is "))


def _checks_denial(
    root: Path, owner: str, repo: str, head: str, dl: _Deadline, extra: Sequence[str] = (), *, app: int | None | str = None
) -> int:
    from scripts.session import merge_checks  # noqa: PLC0415

    verdict = _checks_verdict(root, owner, repo, head, dl, extra, app=app)
    if verdict.kind == merge_checks.CLEAR:
        return 0
    why = "; ".join(_with_fallback(r, extra) for r in verdict.reasons)
    if verdict.kind == merge_checks.REFUSE:
        waiting = [_gate_waiting(r) for r in verdict.reasons]
        if any(waiting):
            why += _GATE_WAIT
        if all(waiting):
            return _deny(f"checks: REFUSE: {why} on {head[:12]}; never merge past a required check (Decision 264)")
        if any(r.startswith(f"{merge_checks.GATE_CHECK} concluded ") for r in verdict.reasons):
            why += f" (the {merge_checks.GATE_CHECK} check summary names why)"
        return _deny(
            f"checks: REFUSE: {why} on {head[:12]}. Fix the check with a new push and wait for its CI-green wake; "
            "never merge past a red required check (Decision 264)"
        )
    return _deny(f"checks: UNAVAILABLE: {why}; retry the merge later, or the operator merges in the GitHub UI")


def _config_rel() -> str:
    from ontheloop.paths import contract_rel  # noqa: PLC0415

    return contract_rel("project-configuration.yaml")


def _plans_prefix(root: Path) -> str:
    """The plans folder of the project at root, never of the working directory, which a session can leave anywhere."""
    from ontheloop.paths import PathRoleError, ProjectRootNotFound, resolve, role_rel  # noqa: PLC0415

    try:
        return role_rel("plans", resolve(root))
    except (PathRoleError, ProjectRootNotFound) as exc:
        raise _Unavailable(f"the plans folder could not be read: {exc}") from exc


def _show(root: Path, rev: str, dl: _Deadline) -> str | None:
    out = _git(root, "show", f"{rev}:{_config_rel()}", dl=dl, step="persona config")
    return out.stdout if out.returncode == 0 else None


def _persona_leg(root: Path, head: str, merge_base: str, dl: _Deadline) -> tuple[list[str], str | None]:
    """Kept for the deadline suite's unedited asserts (Decision 235); delegates to _persona_leg_app."""
    extra, _app, refusal = _persona_leg_app(root, head, merge_base, dl)
    return extra, refusal


def _app_row(text: str | None, missing: str) -> int | None | str:
    from scripts.session import merge_checks  # noqa: PLC0415

    return merge_checks.verdict_app_id(text) if text is not None else missing


def _persona_leg_app(root: Path, head: str, merge_base: str, dl: _Deadline) -> tuple[list[str], int | None | str, str | None]:
    """The persona checks an actions row adds, the verdict App id main names, or a denial reason."""
    from scripts.session import merge_checks  # noqa: PLC0415

    config = _config_rel()
    unavailable = "verdict-source: UNAVAILABLE: {}; retry later, or the operator merges in the GitHub UI"
    text = _show(root, "refs/remotes/origin/main", dl)
    sources = merge_checks.verdict_sources(text) if text is not None else f"{config} is unreadable on origin/main"
    if isinstance(sources, str):
        return [], None, unavailable.format(sources)
    diff = _git(root, "diff", "--name-only", "--no-renames", merge_base, head, dl=dl, step="persona diff")
    if diff.returncode != 0:
        return [], None, unavailable.format(f"the PR's changed files could not be read: {diff.stderr.strip()[:200]}")
    changed = [line for line in diff.stdout.splitlines() if line]
    if config in changed:
        base_text, head_text = _show(root, merge_base, dl), _show(root, head, dl)
        base = (
            merge_checks.verdict_sources(base_text)
            if base_text is not None
            else "the merge base's configuration is unreadable"
        )
        if isinstance(base, str):
            return [], None, unavailable.format(base)
        new = merge_checks.verdict_sources(head_text) if head_text is not None else "the file is gone"
        if isinstance(new, str):
            return [], None, f"verdict-source: REFUSE: the PR head's gates rows do not read: {new}"
        back = merge_checks.switch_backs(base, new)
        if back:
            return (
                [],
                None,
                (
                    f"verdict-source: REFUSE: this PR returns {', '.join(back)} from actions to in_session; "
                    "the operator merges it in the GitHub UI (Decision 264 cl.5)"
                ),
            )
        head_app = _app_row(head_text, "the file is gone")
        if isinstance(head_app, str):
            return [], None, f"verdict-source: REFUSE: the PR head's {merge_checks.VERDICT_APP_ROW} does not read: {head_app}"
        base_app = _app_row(base_text, "the merge base's configuration is unreadable")
        if isinstance(base_app, str):
            return [], None, unavailable.format(f"{merge_checks.VERDICT_APP_ROW} on the merge base does not read: {base_app}")
        off = merge_checks.runs_switched_off(base_text or "", head_text or "")
        if off:
            return (
                [],
                None,
                (
                    f"verdict-source: REFUSE: this PR turns advisory_runs off for {', '.join(off)}; "
                    "the operator merges it in the GitHub UI"
                ),
            )
        if merge_checks.app_id_changed(base_app, head_app):
            return (
                [],
                None,
                (
                    f"verdict-source: REFUSE: this PR changes {merge_checks.VERDICT_APP_ROW}; "
                    "the operator merges it in the GitHub UI (Decision 271 cl.3)"
                ),
            )
    app = merge_checks.verdict_app_id(text) if text is not None else None
    return merge_checks.persona_checks(sources, merge_checks.persona_class(changed, _plans_prefix(root))), app, None


@dataclass(frozen=True)
class _Call:
    owner: str
    repo: str
    number: int
    expected: str | None
    message: str | None
    is_merge: bool


_SCOUT_RESERVE = 10.0
_SCOUT_START = 3.0
_SCOUT_STALE_MSG = (
    "merge-gate: scout-inputs: STALE: main changed what the decision scout read for {plans} since this PR's base. "
    "Update the branch (mcp__github__update_pull_request_branch) and `git pull --ff-only` the updated head; "
    'pr-validate then fails "re-scout required" on that plan: re-run the decision scout there, record its row, push, '
    "wait for the CI-green wake on the new head (subscribe_pr_activity, never poll), then merge (Decision 288)."
)


def _scout_inputs(root: Path, ref: str, merge_base: str, dl: _Deadline) -> tuple[str, str]:
    """(CLEAR, STALE or UNAVAILABLE, reason) of the plan check, which runs as its own program."""
    budget = max(dl.left("scout inputs") - _SCOUT_RESERVE, 0.0)
    argv = [sys.executable, "-E", "-s", "-m", "scripts.session.merge_scout_inputs", "--root", str(root)]
    argv += ["--head-ref", ref, "--base-ref", "refs/remotes/origin/main", "--merge-base", merge_base]
    try:
        done = _exec([*argv, "--timeout", f"{budget:.1f}"], root, budget + _SCOUT_START)
    except subprocess.TimeoutExpired as exc:
        raise _Unavailable("deadline spent (scout inputs)") from exc
    said, _, reason = done.stdout.strip().partition(" reason=")
    kind = {0: "CLEAR", 1: "STALE"}.get(done.returncode, "UNAVAILABLE")
    if not said.startswith(f"MERGE-SCOUT-INPUTS {kind} "):
        return "UNAVAILABLE", f"the check exited {done.returncode} without a verdict"
    return kind, reason


def _scout_inputs_denial(root: Path, ref: str, merge_base: str, dl: _Deadline) -> int | None:
    """Decision 288: refuse a plan whose scout inputs main moved. None means clear."""
    kind, reason = _scout_inputs(root, ref, merge_base, dl)
    if kind == "CLEAR":
        return None
    if kind == "STALE":
        sys.stderr.write(_SCOUT_STALE_MSG.format(plans=reason) + "\n")
        return 2
    return _deny(f"scout-inputs: UNAVAILABLE: {reason}; retry later, or the operator merges in the GitHub UI")


def _judge(root: Path, call: _Call, dl: _Deadline) -> int:
    from scripts.session import merge_checks, merge_overlap  # noqa: PLC0415

    ref = f"refs/merge-overlap/pr/{call.number}"
    fetched = _fetch(root, call.number, dl)
    if fetched.returncode != 0:
        return _deny(f"fetch failed (unavailable): {fetched.stderr.strip()[:300]}")
    head = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}", dl=dl, step="head").stdout.strip()
    if call.expected is not None:
        want = _git(root, "rev-parse", "--verify", f"{call.expected}^{{commit}}", dl=dl, step="expectedHeadSha")
        if want.returncode != 0 or want.stdout.strip() != head:
            resolved = want.stdout.strip() or "nothing"
            return _deny(f"expectedHeadSha {call.expected} (resolves to {resolved}) differs from the fetched PR head {head}")
    dl.left("overlap")
    verdict = merge_overlap.overlap(root, ref, "refs/remotes/origin/main")
    if (
        verdict.kind == merge_overlap.UNAVAILABLE
        and _git(root, "rev-parse", "--is-shallow-repository", dl=dl, step="shallow").stdout.strip() == "true"
    ):
        if _fetch(root, call.number, dl, "--deepen=500").returncode == 0:
            dl.left("overlap")
            verdict = merge_overlap.overlap(root, ref, "refs/remotes/origin/main")
    if verdict.kind == merge_overlap.CLEAR:
        if call.message is not None:
            from scripts.session import session_trailer  # noqa: PLC0415

            dl.left("trailer")
            denial = session_trailer.gate_denial(
                root=root, base_ref="refs/remotes/origin/main", head_ref=ref, message=call.message
            )
            if denial is not None:
                return _deny(denial)
        if call.is_merge and call.expected is None:
            return _deny(
                "checks: expectedHeadSha is required: merge naming the head whose CI-green wake you received "
                f"(expectedHeadSha={head})"
            )
        if not _HEX40.match(head):
            return _deny(f"checks: UNAVAILABLE: fetched head {head!r} is not a 40-hex sha")
        scout = _scout_inputs_denial(root, ref, verdict.merge_base, dl)
        if scout is not None:
            return scout
        extra, app, refusal = _persona_leg_app(root, head, verdict.merge_base, dl)
        if refusal is not None:
            return _deny(refusal)
        if app is not None:
            extra = [*extra, merge_checks.GATE_CHECK]
        return _checks_denial(root, call.owner, call.repo, head, dl, extra, app=app)
    if verdict.kind == merge_overlap.OVERLAP:
        sys.stderr.write(
            _OVERLAP_MSG.format(files=", ".join(verdict.files), base=verdict.merge_base[:12], behind=verdict.behind) + "\n"
        )
        return 2
    return _deny(f"UNAVAILABLE: {verdict.reason}")


def run(raw: str) -> int:
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        return _deny(f"malformed JSON payload on a merge tool (unavailable): {exc}")
    if not isinstance(payload, dict):
        return _deny("payload is not an object (unavailable)")
    name = payload.get("tool_name")
    if not isinstance(name, str) or not _TOOL.match(name):
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return _deny("tool_input missing (unavailable)")
    dl = _Deadline()
    number: int | None = None
    try:
        root = _engine_root()
        url = _git(root, "config", "--get", "remote.origin.url", dl=dl, step="origin")
        origin = parse_origin(url.stdout) if url.returncode == 0 else None
        if origin is None:
            return _deny("UNAVAILABLE: this checkout's origin is missing or unparseable")
        owner, repo = tool_input.get("owner"), tool_input.get("repo")
        if not (isinstance(owner, str) and isinstance(repo, str)):
            return _deny("owner/repo missing from tool_input (unavailable)")
        if (owner.casefold(), repo.casefold()) != (origin[0].casefold(), origin[1].casefold()):
            return 0
        number = _pull_number(tool_input.get("pullNumber"))
        if number is None:
            return _deny(f"pullNumber {tool_input.get('pullNumber')!r} is not a positive integer (malformed)")
        expected = tool_input.get("expectedHeadSha")
        if expected is not None and not (isinstance(expected, str) and _SHA.match(expected)):
            return _deny(f"expectedHeadSha {expected!r} is malformed (need 4-40 hex digits)")
        message = tool_input.get("commit_message")
        if message is not None and not isinstance(message, str):
            return _deny(f"commit_message {type(message).__name__} is not a string (malformed)")
        call = _Call(origin[0], origin[1], number, expected, message, name.endswith("merge_pull_request"))
        return _judge(root, call, dl)
    except _Unavailable as exc:
        return _deny(f"UNAVAILABLE: {exc}")
    except (OSError, subprocess.SubprocessError) as exc:
        return _deny(f"unavailable: {exc}")
    finally:
        if number is not None:
            _cleanup(root, number)


def main() -> int:
    return run(sys.stdin.read())


if __name__ == "__main__":
    sys.exit(main())
