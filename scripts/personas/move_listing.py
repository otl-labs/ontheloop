"""The listing fallback for a truncated compare list (rec-6325): declared folder moves are paired, not counted.

route.changed_files calls listing() when GitHub's compare list reaches the limit. It reads the merge-base and head git
trees, pairs the files of each plan-declared byte-identical folder move with scripts.checks.verification.directory_moves
(the one pair rule, rule read from the trusted root, never the PR head), and returns a known listing when the unpaired
files stay under the limit. Every other case returns (compare_files, True), today's unknown listing.
"""

from __future__ import annotations

import difflib
import json
import re
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from scripts.checks.verification import directory_moves
from scripts.paths import contract_rel, role_rel
from scripts.personas import resolve_pr

MOVED_UNCHANGED = "moved_unchanged"
MAX_PATCHES = 100
BLOB_SECONDS = 120.0
BLOB_CAP = 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}")
TYPES = ("blob", "tree", "commit")
Tree = dict[str, tuple[str, str, str]]


class _Refuse(Exception):
    pass


def _read_tree(repo: str, sha: str, token: str | None) -> Tree:
    status, raw = resolve_pr.request("GET", f"/repos/{repo}/git/trees/{sha}?recursive=1", token)
    doc = json.loads(raw) if status == 200 else None
    if not isinstance(doc, dict) or not isinstance(doc.get("tree"), list) or doc.get("truncated") is not False:
        raise _Refuse("tree read")
    out: Tree = {}
    for item in doc["tree"]:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind not in TYPES:
            raise _Refuse("entry type")
        if kind == "tree":
            continue
        path, mode, blob = item.get("path"), item.get("mode"), item.get("sha")
        if not all(isinstance(v, str) and v for v in (path, mode, blob)):
            raise _Refuse("entry fields")
        out[path] = (mode, blob, kind)
    return out


def _moves(
    repo: str,
    head_sha: str,
    token: str | None,
    changed: set[str],
    head: Tree,
    fetch_text: Callable[..., Any],
    parse_plan: Any,
    plan_path: re.Pattern[str],
) -> list[directory_moves.Move]:
    moves: list[directory_moves.Move] = []
    for path in sorted(p for p in changed if p in head and plan_path.fullmatch(p)):
        plan = parse_plan(fetch_text(repo, path, head_sha, token))
        rows = plan.get("scope") if isinstance(plan, dict) else None
        moves += directory_moves.declared_moves(rows if isinstance(rows, list) else [])
    for i, one in enumerate(moves):
        for other in moves[i + 1 :]:
            if any(
                a.startswith(b) or b.startswith(a) for a in (one.from_dir, one.to_dir) for b in (other.from_dir, other.to_dir)
            ):
                raise _Refuse("overlapping moves")
    if not moves:
        raise _Refuse("no declared move")
    return moves


def _rule(root: Path) -> directory_moves.Rule:
    contract = yaml.safe_load((root / contract_rel("implement-scope-boundary.yaml")).read_text(encoding="utf-8"))
    caps = yaml.safe_load((root / role_rel("executor_capabilities")).read_text(encoding="utf-8"))
    rule = directory_moves.load_rule(contract, caps)
    if rule is None:
        raise _Refuse("no rule")
    return rule


def _blob_text(repo: str, sha: str, token: str | None, deadline: float) -> str | None:
    if not SHA.fullmatch(sha) or time.monotonic() >= deadline:
        return None
    status, raw = resolve_pr.request(
        "GET", f"/repos/{repo}/git/blobs/{urllib.parse.quote(sha)}", token, accept="application/vnd.github.raw+json"
    )
    if status != 200 or len(raw) > BLOB_CAP:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _patch(repo: str, path: str, base: Tree, head: Tree, token: str | None, deadline: float) -> str | None:
    old, new = base.get(path), head.get(path)
    if (old and old[2] == "commit") or (new and new[2] == "commit"):
        return None
    old_text = "" if old is None else _blob_text(repo, old[1], token, deadline)
    new_text = "" if new is None else _blob_text(repo, new[1], token, deadline)
    if old_text is None or new_text is None:
        return None
    lines = list(difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), lineterm="", n=3))[2:]
    return "\n".join(lines) or None


def _entries(
    repo: str, compare: list[dict[str, Any]], residual: set[str], base: Tree, head: Tree, token: str | None, patches: bool
) -> list[dict[str, Any]]:
    kept = [
        f
        for f in compare
        if f.get("filename") in residual and (not f.get("previous_filename") or f["previous_filename"] in residual)
    ]
    named = {str(n) for f in kept for n in (f.get("filename"), f.get("previous_filename")) if n}
    deadline = time.monotonic() + BLOB_SECONDS
    out = list(kept)
    for index, path in enumerate(sorted(residual - named)):
        status = "added" if path not in base else "removed" if path not in head else "modified"
        entry: dict[str, Any] = {"filename": path, "status": status}
        if patches and index < MAX_PATCHES:
            patch = _patch(repo, path, base, head, token, deadline)
            if patch:
                entry["patch"] = patch
        out.append(entry)
    return out


def _listing(
    repo: str,
    compare: list[dict[str, Any]],
    merge_base: str,
    head_sha: str,
    token: str | None,
    root: Path,
    limit: int,
    fetch_text: Callable[..., Any],
    parse_plan: Any,
    plan_path: re.Pattern[str],
    patches: bool,
) -> list[dict[str, Any]]:
    base, head = _read_tree(repo, merge_base, token), _read_tree(repo, head_sha, token)
    changed = {p for p in base.keys() | head.keys() if base.get(p, ("",))[:2] != head.get(p, ("",))[:2]}
    moves = _moves(repo, head_sha, token, changed, head, fetch_text, parse_plan, plan_path)
    rule = _rule(root)
    blobs_base = {p: v[:2] for p, v in base.items() if v[2] == "blob"}
    blobs_head = {p: v[:2] for p, v in head.items() if v[2] == "blob"}
    if any(directory_moves.refusal(m, rule, blobs_base, blobs_head) for m in moves):
        raise _Refuse("refused move")
    paired = directory_moves.pairs(blobs_base, blobs_head, moves, rule)
    residual = changed - paired
    if len(residual) >= limit:
        raise _Refuse("residual at the limit")
    out = _entries(repo, compare, residual, base, head, token, patches)
    for move in moves:
        count = sum(1 for p in paired if p.startswith(move.from_dir))
        if count:
            out.append(
                {"filename": move.to_dir, "previous_filename": move.from_dir, "status": MOVED_UNCHANGED, "count": count}
            )
    return sorted(out, key=lambda f: str(f["filename"]))


def listing(
    repo: str,
    compare_files: list[dict[str, Any]],
    merge_base: str,
    head_sha: str,
    token: str | None,
    root: Path,
    limit: int,
    fetch_text: Callable[..., Any],
    parse_plan: Any,
    plan_path: re.Pattern[str],
    patches: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    """(files, unknown): a known listing with moved_unchanged entries, or (compare_files, True) on any refusal or fault."""
    try:
        return _listing(
            repo, compare_files, merge_base, head_sha, token, root, limit, fetch_text, parse_plan, plan_path, patches
        ), False
    except Exception:  # noqa: BLE001 - any tree, plan, rule or blob fault keeps today's unknown listing
        return compare_files, True
