"""Forge-neutral scout-input predicate keyed on refs (the merge gate's second-ordered predicate, rec-5654).

  python -m scripts.session.merge_scout_inputs --head-ref REF --base-ref REF [--merge-base SHA] [--root DIR]
      one line `MERGE-SCOUT-INPUTS <KIND> path=<p> candidates=<n> elapsed=<s>s ...`; exit 0 CLEAR, 1 STALE, 2 UNAVAILABLE

STALE means a plan the re-scout barrier examines on the PR has a different scout-input fingerprint on the PR head than on
base_ref merged with the PR. Every fingerprint value comes from scripts.roadmap.plan_fingerprint, imported only for a PR
that changes a plan. It never fetches, never writes into the repository (the merge it computes writes only unreachable git
objects) and fails closed: every failure to compute is UNAVAILABLE.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from ontheloop import paths
from ontheloop.paths.at_ref import rel_in_table
from ontheloop.paths.roles import FORMER_TABLE, ROLES_REL, PathRoleError, parse_roles, shipped_from

CLEAR = "CLEAR"
STALE = "STALE"
UNAVAILABLE = "UNAVAILABLE"
DEFAULT_TIMEOUT = 15.0
PLANS = "plans"
TREE_ROLES = ("decisions", "decisions_archive", "roadmap", "roadmap_archive")
FINGERPRINT_MIN_SCHEMA_VERSION = 6
_SLUG_RE = re.compile(r"[A-Za-z0-9._-]+")
_clock = time.monotonic


@dataclass(frozen=True)
class Verdict:
    kind: str
    plans: tuple[str, ...] = ()
    reason: str = ""
    path: str = ""
    candidates: int = 0
    elapsed: float = 0.0


class _Unavailable(Exception):
    pass


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.end = _clock() + seconds

    def left(self, step: str) -> float:
        remaining = self.end - _clock()
        if remaining <= 0:
            raise _Unavailable(f"deadline spent ({step})")
        return remaining


def _git(root: Path, *args: str, dl: _Deadline | None = None, step: str = "git") -> subprocess.CompletedProcess[bytes]:
    timeout = dl.left(step) if dl is not None else None
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise _Unavailable(f"deadline spent ({step})") from exc
    except OSError as exc:
        raise _Unavailable(f"git could not run ({step}): {exc}") from exc


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").strip()


def _show(root: Path, rev: str, rel: str, dl: _Deadline | None, step: str) -> bytes | None:
    listed = _git(root, "ls-tree", "-z", "--name-only", rev, "--", rel, dl=dl, step=step)
    if listed.returncode != 0:
        raise _Unavailable(f"git ls-tree {rev} failed: {_text(listed.stderr)[:200]}")
    if rel.encode("utf-8") not in listed.stdout.split(b"\0"):
        return None
    shown = _git(root, "show", f"{rev}:{rel}", dl=dl, step=step)
    if shown.returncode != 0:
        raise _Unavailable(f"git show {rev}:{rel} failed: {_text(shown.stderr)[:200]}")
    return shown.stdout


def _quiet_diff(root: Path, merge_base: str, ref: str, paths: list[str], dl: _Deadline | None) -> bool:
    """True when ref changed none of paths since merge_base."""
    result = _git(root, "diff", "--quiet", merge_base, ref, "--", *paths, dl=dl, step="main diff")
    if result.returncode not in (0, 1):
        raise _Unavailable(f"git diff failed: {_text(result.stderr)[:200]}")
    return result.returncode == 0


@dataclass(frozen=True)
class _Layout:
    rels: Mapping[str, str]
    tracked: bool


def _layout(root: Path, rev: str, dl: _Deadline | None = None) -> _Layout:
    """Where rev keeps the plans and tree roles, by its own role table; a rev without one keeps this checkout's layout.

    The change that lets a project's settings override a role path must read rev's settings here too.
    """
    here = {name: paths.role_rel(name) for name in (PLANS, *TREE_ROLES)}

    def read(rel: str) -> str | None:
        raw = _show(root, rev, rel, dl, "role table")
        return None if raw is None else raw.decode("utf-8")

    try:
        table_rel, text = shipped_from(read)
        if text is None:
            return _Layout(here, False)
        table = parse_roles(text, f"{rev}:{table_rel}")
    except (PathRoleError, UnicodeDecodeError) as exc:
        raise _Unavailable(f"{rev}: the role table does not parse: {exc}") from exc
    project = paths.current()
    instance_rel = project.instance_root.relative_to(project.project_root).as_posix()
    there = {name: rel_in_table(table, name, instance_rel) or rel for name, rel in here.items()}
    return _Layout(there | {PLANS: there[PLANS].rstrip("/") + "/"}, True)


def _kept(root: Path, rev: str, layout: _Layout, old: _Layout, dl: _Deadline) -> _Layout:
    """layout, with every tree role back at its old place where rev still holds a file there.

    Comparing the old place too is the fail-closed reading of Decision 288 cl.3: refusals only widen.
    """
    held = {name for name in TREE_ROLES if _show(root, rev, old.rels[name], dl, "old place") is not None}
    return _Layout({name: old.rels[name] if name in held else rel for name, rel in layout.rels.items()}, layout.tracked)


def _check_assumed(root: Path, layouts: Mapping[str, _Layout]) -> None:
    """A rev without a table, beside one with a table, must hold every tree file where the assumed layout says."""
    if len({layout.tracked for layout in layouts.values()}) < 2:
        return
    for rev, layout in layouts.items():
        for name in TREE_ROLES if not layout.tracked else ():
            if _show(root, rev, layout.rels[name], None, "assumed layout") is None:
                raise _Unavailable(f"{rev} holds no {ROLES_REL} and no {layout.rels[name]}; update the branch")


def plan_path_re(plans_rel: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(plans_rel)}PLAN-([^/]+)\.yaml$")


def _plan_candidates(root: Path, merge_base: str, head_ref: str, plan_dirs: Collection[str]) -> list[tuple[str, str]]:
    result = _git(root, "diff", "--name-status", "--no-renames", merge_base, head_ref, "--", *sorted(plan_dirs))
    if result.returncode != 0:
        raise _Unavailable(f"git diff failed: {_text(result.stderr)[:200]}")
    found: list[tuple[str, str]] = []
    rules = [plan_path_re(plans_rel) for plans_rel in plan_dirs]
    for line in result.stdout.decode("utf-8", errors="replace").strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        status, path = parts[0].strip()[:1], parts[1].strip()
        if status in ("A", "M") and any(rule.match(path) for rule in rules):
            found.append((status, path))
    return found


def _schema_version(plan: Any, name: str) -> int:
    from pydantic import TypeAdapter, ValidationError  # noqa: PLC0415

    value = plan.get("schema_version") if isinstance(plan, Mapping) else None
    if isinstance(value, bool) or value is None:
        raise _Unavailable(f"{name}: schema_version is absent or not an integer")
    try:
        return TypeAdapter(int).validate_python(value)
    except ValidationError as exc:
        raise _Unavailable(f"{name}: schema_version {value!r} is not an integer") from exc


def _load_plan(raw: bytes, name: str) -> Mapping[str, Any]:
    import yaml  # noqa: PLC0415

    try:
        plan = yaml.safe_load(raw.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise _Unavailable(f"{name}: plan does not parse: {exc}") from exc
    if not isinstance(plan, Mapping):
        raise _Unavailable(f"{name}: plan is not a mapping")
    return plan


def _sidecar_rel(plan: Mapping[str, Any], path: str) -> str:
    slug = plan.get("slug")
    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
        raise _Unavailable(f"{path}: plan has no usable slug (the sidecar lookup needs it)")
    return PurePosixPath(path).with_name("approved").joinpath(f"{slug}.yaml").as_posix()


def _materialise(root: Path, rev: str, layout: _Layout, rels: list[str], dest: Path, dl: _Deadline) -> None:
    """Copy rels, and each tree role from where rev keeps it to where this checkout's fingerprint code reads it."""
    moves = {layout.rels[name]: paths.role_rel(name) for name in TREE_ROLES} | {rel: rel for rel in rels}
    for source, rel in moves.items():
        data = _show(root, rev, source, dl, "materialise")
        if data is None:
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _conflicts(root: Path, merge_base: str, head_ref: str, base_ref: str, dl: _Deadline) -> tuple[str, set[str]]:
    result = _git(
        root,
        "merge-tree",
        "--write-tree",
        f"--merge-base={merge_base}",
        "-z",
        "--name-only",
        "--no-messages",
        base_ref,
        head_ref,
        dl=dl,
        step="merge-tree",
    )
    if result.returncode not in (0, 1):
        raise _Unavailable(f"git merge-tree --write-tree exited {result.returncode}: {_text(result.stderr)[:200]}")
    fields = result.stdout.split(b"\0")
    tree = fields[0].decode("ascii", errors="replace").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", tree):
        raise _Unavailable(f"git merge-tree printed no tree id: {tree[:80]!r}")
    return tree, {f.decode("utf-8", errors="replace") for f in fields[1:] if f}


def _projection(fp: Any, plan: Mapping[str, Any], tree: Any, sidecar_text: bytes | None) -> dict[str, Any]:
    from scripts.roadmap import approved_words  # noqa: PLC0415

    sidecar = approved_words.parse_sidecar(sidecar_text.decode("utf-8")) if sidecar_text is not None else None
    return dict(fp.projection(plan, tree, sidecar))


def _read_tree_plan(base: Path, rel: str, name: str) -> Mapping[str, Any]:
    path = base / rel
    if not path.is_file():
        raise _Unavailable(f"{name}: plan is absent from the compared tree")
    return _load_plan(path.read_bytes(), name)


def _sidecar_bytes(base: Path, plan: Mapping[str, Any], rel: str) -> bytes | None:
    path = base / _sidecar_rel(plan, rel)
    return path.read_bytes() if path.is_file() else None


def _compare(
    root: Path,
    merge_base: str,
    head_ref: str,
    tree_id: str,
    places: tuple[_Layout, _Layout],
    candidates: list[tuple[str, str]],
    dl: _Deadline,
) -> list[tuple[str, list[str]]]:
    from scripts.roadmap import plan_fingerprint as fp  # noqa: PLC0415

    plans = {path: _load_plan(_must(_show(root, head_ref, path, dl, "head plan"), path), path) for _, path in candidates}
    sidecars = [_sidecar_rel(plan, path) for path, plan in plans.items()]
    rels = _fixed_files() + [path for _, path in candidates] + sidecars
    with tempfile.TemporaryDirectory() as head_dir, tempfile.TemporaryDirectory() as merged_dir:
        head_base, merged_base = Path(head_dir), Path(merged_dir)
        _materialise(root, head_ref, places[0], rels, head_base, dl)
        _materialise(root, tree_id, places[1], rels, merged_base, dl)
        head_tree, merged_tree = fp.load_tree(head_base), fp.load_tree(merged_base)
        moved: list[tuple[str, list[str]]] = []
        for status, path in candidates:
            name = Path(path).name
            head_plan = _read_tree_plan(head_base, path, name)
            head_payload = _projection(fp, head_plan, head_tree, _sidecar_bytes(head_base, head_plan, path))
            head_fp = fp.fingerprint(head_payload)
            if status == "M" and _unchanged_plan(root, merge_base, path, name, fp, head_tree, head_fp, dl):
                continue
            merged_plan = _read_tree_plan(merged_base, path, name)
            merged_payload = _projection(fp, merged_plan, merged_tree, _sidecar_bytes(merged_base, merged_plan, path))
            if fp.fingerprint(merged_payload) != head_fp:
                keys = sorted(
                    k for k in set(head_payload) | set(merged_payload) if head_payload.get(k) != merged_payload.get(k)
                )
                moved.append((name, keys))
        return moved


def _must(data: bytes | None, path: str) -> bytes:
    if data is None:
        raise _Unavailable(f"{path}: plan is absent from the PR head")
    return data


def _unchanged_plan(
    root: Path, merge_base: str, path: str, name: str, fp: Any, head_tree: Any, head_fp: str, dl: _Deadline
) -> bool:
    """The barrier's compared-plan rule: the base version and base sidecar give the head's fingerprint on the head tree."""
    raw = _show(root, merge_base, path, dl, "base plan")
    if raw is None:
        return False
    base_plan = _load_plan(raw, name)
    sidecar = _show(root, merge_base, _sidecar_rel(base_plan, path), dl, "base sidecar")
    return bool(fp.fingerprint(_projection(fp, base_plan, head_tree, sidecar)) == head_fp)


def _guard_conflicts(conflicts: set[str], watched: set[str]) -> None:
    hit = sorted(conflicts & watched)
    if hit:
        raise _Unavailable(
            f"a scout input conflicts between main and this PR ({', '.join(hit)}); rebase locally with "
            "scripts.session.rebase_resolve per git-ops commit_flow_time (rebase_resolve)"
        )


def _fixed_files() -> list[str]:
    """The fingerprint's tree files that no role locates."""
    from scripts.roadmap.plan_fingerprint import tree_files  # noqa: PLC0415

    return sorted(set(tree_files()) - {paths.role_rel(name) for name in TREE_ROLES})


def _judge(root: Path, head_ref: str, base_ref: str, merge_base: str, timeout: float) -> Verdict:
    head, old = _layout(root, head_ref), _layout(root, merge_base)
    entries = _plan_candidates(root, merge_base, head_ref, {head.rels[PLANS], old.rels[PLANS]})
    if not entries:
        return Verdict(CLEAR, path="no-plan")
    layouts = {merge_base: old, base_ref: _layout(root, base_ref), head_ref: head}
    _check_assumed(root, layouts)
    tree = {*_fixed_files(), *(layout.rels[name] for layout in layouts.values() for name in TREE_ROLES)}
    plan_dirs = {layout.rels[PLANS] for layout in layouts.values()}
    if _quiet_diff(root, merge_base, base_ref, sorted(tree | plan_dirs), None):
        return Verdict(CLEAR, path="main-unchanged")
    dl = _Deadline(timeout)
    candidates: list[tuple[str, str]] = []
    watched = set(tree)
    for status, path in entries:
        plan = _load_plan(_must(_show(root, head_ref, path, dl, "schema"), path), path)
        if _schema_version(plan, path) >= FINGERPRINT_MIN_SCHEMA_VERSION:
            candidates.append((status, path))
            homes = {path, *(f"{plan_dir}{PurePosixPath(path).name}" for plan_dir in plan_dirs)}
            watched |= homes | {_sidecar_rel(plan, home) for home in homes}
    if not candidates:
        return Verdict(CLEAR, path="no-candidate")
    if _quiet_diff(root, merge_base, base_ref, sorted(watched), dl):
        return Verdict(CLEAR, path="inputs-unchanged", candidates=len(candidates))
    tree_id, conflicts = _conflicts(root, merge_base, head_ref, base_ref, dl)
    _guard_conflicts(conflicts, watched | {ROLES_REL, FORMER_TABLE})
    places = (head, _layout(root, tree_id, dl))
    moved = _compare(root, merge_base, head_ref, tree_id, places, candidates, dl)
    if not moved and any(head.rels[name] != old.rels[name] for name in TREE_ROLES):
        places = (_kept(root, head_ref, head, old, dl), _kept(root, tree_id, places[1], old, dl))
        moved = _compare(root, merge_base, head_ref, tree_id, places, candidates, dl)
    if moved:
        reason = "; ".join(f"{name}: scout inputs moved on main ({', '.join(keys)})" for name, keys in moved)
        return Verdict(STALE, tuple(name for name, _ in moved), reason, "computed", len(candidates))
    return Verdict(CLEAR, path="computed", candidates=len(candidates))


def judge(root: Path, head_ref: str, base_ref: str, merge_base: str, timeout: float = DEFAULT_TIMEOUT) -> Verdict:
    started = _clock()
    try:
        with paths.use_project(root):
            verdict = _judge(Path(root), head_ref, base_ref, merge_base, timeout)
    except _Unavailable as exc:
        verdict = Verdict(UNAVAILABLE, reason=str(exc))
    except Exception as exc:  # noqa: BLE001 - fail closed: every failure to compute refuses, never a crash
        verdict = Verdict(UNAVAILABLE, reason=f"{type(exc).__name__}: {exc}")
    return Verdict(verdict.kind, verdict.plans, verdict.reason, verdict.path, verdict.candidates, _clock() - started)


def format_line(verdict: Verdict) -> str:
    line = f"MERGE-SCOUT-INPUTS {verdict.kind} path={verdict.path or 'none'} candidates={verdict.candidates}"
    line += f" elapsed={verdict.elapsed:.1f}s"
    return f"{line} reason={verdict.reason}" if verdict.reason else line


_EXIT: dict[str, int] = {CLEAR: 0, STALE: 1, UNAVAILABLE: 2}


def _merge_base(root: Path, base_ref: str, head_ref: str) -> str:
    result = _git(root, "merge-base", base_ref, head_ref)
    if result.returncode != 0 or not _text(result.stdout):
        raise _Unavailable(f"no merge-base of {base_ref} and {head_ref}: {_text(result.stderr) or 'unresolved'}")
    return _text(result.stdout)


def main(argv: list[str] | None = None, *, run: Callable[..., Verdict] = judge) -> int:
    parser = argparse.ArgumentParser(prog="merge_scout_inputs")
    parser.add_argument("--head-ref", required=True)
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--merge-base")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    try:
        root = args.root or paths.current().project_root
        merge_base = args.merge_base or _merge_base(root, args.base_ref, args.head_ref)
    except (_Unavailable, paths.ProjectRootNotFound) as exc:
        verdict = Verdict(UNAVAILABLE, reason=str(exc))
    else:
        verdict = run(root, args.head_ref, args.base_ref, merge_base, args.timeout)
    print(format_line(verdict))
    return _EXIT[verdict.kind]


if __name__ == "__main__":
    sys.exit(main())
