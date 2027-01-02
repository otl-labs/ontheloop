"""The review-context verb: the GitHub-shaped inputs of a code-class route, fetched once and written as prepared data.

Run in the prepare job with GH_TOKEN only when routes.json routes a code-class persona, else a no-op line. It writes
prepared/review-context.json in the shape review_input reads (compare from the merge base to head, merge-base texts of the
changed or removed Python files under tests/ or a source root main declares, the head's check runs with app id and slug,
the issue comments of recorded authors, the author's association and the head ref). Any API error writes failure-<route>.json
input_incomplete instead and never a partial file. The one stdlib GitHub client is resolve_pr.request; nothing here reads
a secret but GH_TOKEN, and persona code never calls it.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from scripts.checks._source_roots import prefixes, require_source_roots
from scripts.personas import execute, git_contents, resolve_pr, snapshot
from scripts.personas import route as route_mod
from scripts.personas.wake import BOT_LOGIN

CONTEXT = Path("prepared") / "review-context.json"
PAGE = 100
MAX_PAGES = 10
KEEP_BASE = ("modified", "changed", "removed", "renamed")
BASE_SECONDS = 240.0


class FetchError(Exception):
    pass


def _get(path: str, token: str | None, accept: str = "application/vnd.github+json") -> tuple[int, bytes]:
    return resolve_pr.request("GET", path, token, accept=accept)


def _json_pages(path: str, token: str | None, key: str | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    joiner = "&" if "?" in path else "?"
    for page in range(1, MAX_PAGES + 1):
        status, raw = _get(f"{path}{joiner}per_page={PAGE}&page={page}", token)
        if status != 200:
            raise FetchError(f"GET {path} returned {status}")
        data = json.loads(raw)
        batch = data.get(key) if key and isinstance(data, dict) else data
        if not isinstance(batch, list):
            raise FetchError(f"GET {path} did not return a list")
        rows.extend(r for r in batch if isinstance(r, dict))
        if len(batch) < PAGE:
            return rows
    raise FetchError(f"GET {path} has more than {MAX_PAGES} pages")


def _check_list(files: list[dict[str, Any]], base: git_contents.Tree, head: git_contents.Tree) -> None:
    """The list names exactly the paths that differ; a declared folder move covers its paired paths."""
    named: set[str] = set()
    for item in files:
        if item.get("status") in ("unchanged", route_mod.MOVED_UNCHANGED):
            continue
        named.add(str(item.get("filename")))
        if item.get("status") == "renamed" and item.get("previous_filename"):
            named.add(str(item["previous_filename"]))
    changed = git_contents.changed_paths(base, head)
    left = changed - named
    for item in files:
        if item.get("status") != route_mod.MOVED_UNCHANGED:
            continue
        old_dir, new_dir = str(item.get("previous_filename")), str(item.get("filename"))
        pairs = [(p, new_dir + p.removeprefix(old_dir)) for p in left if p.startswith(old_dir)]
        pairs = [(o, n) for o, n in pairs if n in left and o in base and n in head and base[o][:2] == head[n][:2]]
        if len(pairs) != item.get("count"):
            raise FetchError(f"the moved folder {new_dir} does not pair {item.get('count')} paths")
        left -= {p for pair in pairs for p in pair}
    if left or named - changed:
        raise FetchError(
            f"the changed-file list differs from the trees: not named {sorted(left)}, not changed {sorted(named - changed)}"
        )


def _old_content(repo: str, path: str, base: git_contents.Tree, token: str | None, deadline: float) -> bytes | None:
    entry = base.get(path)
    if entry is None:
        return None
    mode, blob_id, kind = entry
    if kind == "commit":
        return f"Subproject commit {blob_id}\n".encode()
    data = git_contents.blob(repo, blob_id, token, git_contents.CONTENT_CAP, deadline)
    if data is None:
        raise FetchError(f"the merge-base content of {path} could not be read")
    return data


def _new_content(path: str, head: git_contents.Tree, root: Path) -> bytes | None:
    entry = head.get(path)
    if entry is None:
        return None
    if entry[2] == "commit":
        return f"Subproject commit {entry[1]}\n".encode()
    data = snapshot.read_bytes(root, path)
    if data is None:
        raise FetchError(f"the head content of {path} is not in the copy")
    return data


def _diff(
    repo: str, files: list[dict[str, Any]], base: git_contents.Tree, head: git_contents.Tree, token: str | None
) -> tuple[str, dict[str, bytes]]:
    """One section per entry, from the merge-base content and the head copy; also the merge-base contents read."""
    root = snapshot.snapshot_dir()
    deadline = time.monotonic() + BASE_SECONDS
    parts: list[str] = []
    olds: dict[str, bytes] = {}
    for item in files:
        name = str(item.get("filename"))
        status = item.get("status")
        old_name = str(item.get("previous_filename") or name)
        if status == route_mod.MOVED_UNCHANGED:
            parts.append(f"moved unchanged: {old_name} -> {name} ({item.get('count')} files, no content change)")
            continue
        if status == "unchanged":
            continue
        old = _old_content(repo, old_name, base, token, deadline)
        if old is not None:
            olds[old_name] = old
        new = _new_content(name, head, root)
        header = f"diff --git a/{old_name} b/{name}"
        problem = None if new is None else git_contents.entry_problem(new)
        if problem:
            parts.append(f"{header}\ncontent not shown: {problem}")
            continue
        old_mode, new_mode = (base.get(old_name) or (None,))[0], (head.get(name) or (None,))[0]
        parts.append(f"{header}\n{git_contents.patch(old, new, old_mode, new_mode, old_name, name)}")
    return "\n".join(parts), olds


def _base_paths(files: list[dict[str, Any]]) -> list[str]:
    folders = ("tests/", *prefixes(require_source_roots(execute.trusted_root())))
    paths: list[str] = []
    for item in files:
        if item.get("status") not in KEEP_BASE:
            continue
        name = str(item.get("previous_filename") or item.get("filename"))
        if name.endswith(".py") and name.startswith(folders) and name not in paths:
            paths.append(name)
    return paths


def _changes(
    repo: str, files: list[dict[str, Any]], merge_base: str, head: str, token: str | None
) -> tuple[str, dict[str, str]]:
    """(diff, merge-base texts) of a list that names exactly what differs between the two commits."""
    base_tree = git_contents.read_tree(repo, merge_base, token)
    head_tree = git_contents.read_tree(repo, head, token)
    _check_list(files, base_tree, head_tree)
    diff, olds = _diff(repo, files, base_tree, head_tree, token)
    texts: dict[str, str] = {}
    for path in _base_paths(files):
        if path in olds:
            try:
                texts[path] = olds[path].decode("utf-8")
            except UnicodeDecodeError:
                continue
    return diff, texts


def _recorded(repo: str, comments: list[dict[str, Any]], token: str | None) -> list[dict[str, Any]]:
    """The comments of recorded authors, as posted and in order: resolve_pr's author rule, and the workflow bot."""
    known: dict[tuple[str, bool, object], bool] = {}
    kept: list[dict[str, Any]] = []
    for comment in comments:
        user = comment.get("user") or {}
        login = str(user.get("login") or "")
        if not login:
            continue
        bot = user.get("type") == "Bot"
        key = (login, bot, user.get("id"))
        if key not in known:
            if bot:
                known[key] = login == BOT_LOGIN
            else:
                known[key] = resolve_pr.is_recorded_author(repo, login, token, user.get("id"))
        if known[key]:
            kept.append(comment)
    return kept


def fetch(repo: str, resolution: dict[str, Any], token: str | None) -> dict[str, Any]:
    head = str(resolution["head_sha"])
    files, truncated, merge_base = route_mod.changed_files(repo, str(resolution["base_ref"]), head, token, patches=True)
    if not merge_base:
        raise FetchError("the compare read named no merge base")
    if truncated:
        raise FetchError("the compare listing is truncated")
    diff, texts = _changes(repo, files, merge_base, head, token)
    runs = _json_pages(f"/repos/{repo}/commits/{head}/check-runs", token, "check_runs")
    checks = [
        {
            "name": str(r.get("name") or ""),
            "status": str(r.get("status") or ""),
            "conclusion": r.get("conclusion"),
            "summary": str((r.get("output") or {}).get("summary") or ""),
            "app_id": (r.get("app") or {}).get("id"),
            "app_slug": (r.get("app") or {}).get("slug"),
        }
        for r in runs
    ]
    number = int(resolution["number"])
    posted = _json_pages(f"/repos/{repo}/issues/{number}/comments", token)
    comments = _recorded(repo, posted, token)
    print(f"PERSONA-VERDICT review-context comments={len(comments)} left_out={len(posted) - len(comments)}")
    pull = resolve_pr.get_json(f"/repos/{repo}/pulls/{number}", token)
    pull = pull if isinstance(pull, dict) else {}
    return {
        "merge_base_sha": merge_base,
        "truncated": truncated,
        "files": [
            {k: item[k] for k in ("filename", "status", "previous_filename", "count") if item.get(k) is not None}
            for item in files
        ],
        "diff": diff,
        "merge_base_texts": texts,
        "check_runs": checks,
        "body_author_association": str(pull.get("author_association") or ""),
        "body_author_login": str((pull.get("user") or {}).get("login") or ""),
        "comments": [
            {
                "body": str(c.get("body") or ""),
                "author_association": str(c.get("author_association") or ""),
                "author_login": str((c.get("user") or {}).get("login") or ""),
            }
            for c in comments
        ],
        "head_ref": str((pull.get("head") or {}).get("ref") or ""),
    }


def main(argv: list[str]) -> int:
    routes_doc = json.loads(route_mod.ROUTES.read_text(encoding="utf-8"))
    code = route_mod.code_personas()
    wanted = [r for r in routes_doc.get("routes", []) if r in code]
    if not wanted:
        print("PERSONA-VERDICT review-context skip: no code-class route")
        return 0
    resolution = json.loads(resolve_pr.RESOLUTION.read_text(encoding="utf-8"))
    CONTEXT.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc = fetch(os.environ["GITHUB_REPOSITORY"], resolution, os.environ.get("GH_TOKEN"))
    except Exception as exc:  # noqa: BLE001 - any API or parse fault is input_incomplete, never a partial file
        for route_id in wanted:
            (CONTEXT.parent / f"failure-{route_id}.json").write_text(
                json.dumps({"failure": "input_incomplete", "detail": f"the review context could not be fetched: {exc}"}),
                encoding="utf-8",
            )
        print(f"PERSONA-VERDICT review-context failed: input_incomplete ({exc})")
        return 0
    CONTEXT.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    print(f"PERSONA-VERDICT review-context files={len(doc['files'])} truncated={str(doc['truncated']).lower()}")
    return 0
