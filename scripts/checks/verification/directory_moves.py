"""The one pair rule of a declared folder move (rec-6324; contract row declared_directory_move).

A plan declares a move as a Delete row on the old folder carrying moved_to plus a Create row on the new folder. A file
that moves with the same relative path, mode and blob id is paired: both of its paths are sanctioned for the scope check
without scope rows of their own. Anything else (edited, new, unpaired, boundary_patterns) needs its own rows. The rule
lists are read at the diff base, never from the tree being judged, and a failed git read is a reported finding.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import contract_rel, role_rel

KIND = "declared_directory_move"
Entries = Mapping[str, tuple[str, str]]


class DirectoryMoveReadError(Exception):
    """A git read or a base-ref parse failed; the caller reports it, never treats it as empty."""


@dataclass(frozen=True)
class Move:
    from_dir: str
    to_dir: str
    kept_in: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    refused_roots: tuple[str, ...]
    record_roots: tuple[str, ...]
    boundary_patterns: tuple[str, ...]


def _get(row: Any, key: str) -> Any:
    return row.get(key) if isinstance(row, Mapping) else getattr(row, key, None)


def declared_moves(scope_rows: Iterable[Any]) -> list[Move]:
    moves = []
    for row in scope_rows:
        src, dst = _get(row, "file"), _get(row, "moved_to")
        if _get(row, "action") == "Delete" and isinstance(src, str) and src.endswith("/") and isinstance(dst, str) and dst:
            moves.append(Move(src, dst, tuple(_get(row, "old_path_kept_in") or ())))
    return moves


def _strings(value: Any) -> tuple[str, ...] | None:
    ok = isinstance(value, list) and value and all(isinstance(v, str) and v for v in value)
    return tuple(value) if ok else None


def load_rule(contract: Any, capabilities: Any, notes: list[str] | None = None) -> Rule | None:
    notes = notes if notes is not None else []
    rows = contract.get("sanction_rows") if isinstance(contract, dict) else None
    found = [
        r
        for r in (rows.values() if isinstance(rows, dict) else [])
        if isinstance(r, dict) and (r.get("trigger") or {}).get("kind") == KIND
    ]
    if len(found) != 1:
        notes.append(f"{KIND}: {len(found)} rule rows at base (need exactly one) -- no folder move is honoured")
        return None
    trigger = found[0]["trigger"]
    refused, record = _strings(trigger.get("refused_roots")), _strings(trigger.get("record_roots"))
    patterns = _strings(capabilities.get("boundary_patterns")) if isinstance(capabilities, dict) else None
    for name, value in (("trigger.refused_roots", refused), ("trigger.record_roots", record), ("boundary_patterns", patterns)):
        if value is None:
            notes.append(f"{KIND}: {name} is absent or not a non-empty list of strings at base -- no folder move is honoured")
            return None
    return Rule(refused or (), record or (), patterns or ())


def _git(root: Path, args: list[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=root, input=stdin, capture_output=True, check=False)


def _read(root: Path, args: list[str], ok: tuple[int, ...] = (0,), stdin: bytes | None = None) -> bytes:
    try:
        result = _git(root, args, stdin)
    except OSError as exc:
        raise DirectoryMoveReadError(f"git {args[0]} could not run: {exc}") from exc
    if result.returncode not in ok:
        raise DirectoryMoveReadError(
            f"git {' '.join(args[:3])} failed (status {result.returncode}): {result.stderr.decode(errors='replace')[:200]}"
        )
    return result.stdout


def _show_yaml(root: Path, ref: str, rel: str) -> Any:
    if not _read(root, ["ls-tree", "-z", ref, "--", rel]):
        return None
    try:
        return yaml.safe_load(_read(root, ["show", f"{ref}:{rel}"]).decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise DirectoryMoveReadError(f"{rel} at {ref} does not parse: {exc}") from exc


def rule_at(root: Path, ref: str, notes: list[str] | None = None) -> Rule | None:
    _read(root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    contract = _show_yaml(root, ref, contract_rel("implement-scope-boundary.yaml"))
    capabilities = _show_yaml(root, ref, role_rel("executor_capabilities"))
    if contract is None or capabilities is None:
        (notes if notes is not None else []).append(
            f"{KIND}: rule or executor capabilities file absent at {ref} -- no folder move is honoured"
        )
        return None
    return load_rule(contract, capabilities, notes)


def tree_entries(root: Path, ref: str, dirs: list[str]) -> dict[str, tuple[str, str]]:
    out = _read(root, ["ls-tree", "-r", "-z", ref, "--", *dirs])
    entries = {}
    for record in filter(None, out.decode("utf-8", "surrogateescape").split("\0")):
        meta, path = record.split("\t", 1)
        mode, _kind, blob = meta.split()
        entries[path] = (mode, blob)
    return entries


def _mode(path: Path) -> str:
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        return "120000"
    return "100755" if st.st_mode & stat.S_IXUSR else "100644"


def worktree_entries(root: Path, dirs: list[str]) -> dict[str, tuple[str, str]]:
    out = _read(root, ["ls-files", "-c", "-o", "--exclude-standard", "-z", "--", *dirs])
    paths = sorted({p for p in out.decode("utf-8", "surrogateescape").split("\0") if p and os.path.lexists(root / p)})
    modes = {p: _mode(root / p) for p in paths}
    plain = [p for p in paths if modes[p] != "120000"]
    hashes: dict[str, str] = {}
    if plain:
        digest = _read(
            root, ["hash-object", "--stdin-paths"], stdin="\n".join(plain).encode("utf-8", "surrogateescape") + b"\n"
        )
        hashes.update(zip(plain, digest.decode().split(), strict=True))
    for p in paths:
        if modes[p] == "120000":
            hashes[p] = (
                _read(root, ["hash-object", "--stdin"], stdin=os.readlink(root / p).encode("utf-8", "surrogateescape"))
                .decode()
                .strip()
            )
    return {p: (modes[p], hashes[p]) for p in paths}


def _under(path: str, folder: str) -> bool:
    return path.startswith(folder)


def _root_hit(folder: str, roots: tuple[str, ...]) -> bool:
    return any(folder.startswith(r) or r.startswith(folder) for r in roots)


def refusal(move: Move, rule: Rule, base: Entries, head: Entries) -> str | None:
    for folder in (move.from_dir, move.to_dir):
        if _root_hit(folder, rule.refused_roots):
            return f"{folder} is under a refused root"
    if move.from_dir.startswith(move.to_dir) or move.to_dir.startswith(move.from_dir):
        return "one folder is inside the other"
    if any(_under(p, move.to_dir) for p in base):
        return f"{move.to_dir} already holds files at base"
    if any(_under(p, move.from_dir) for p in head):
        return f"{move.from_dir} still holds files after the move"
    return None


def pairs(base: Entries, head: Entries, moves: list[Move], rule: Rule) -> set[str]:
    paired: set[str] = set()
    for move in moves:
        if refusal(move, rule, base, head) is not None:
            continue
        for old, entry in base.items():
            if not _under(old, move.from_dir):
                continue
            new = move.to_dir + old[len(move.from_dir) :]
            if head.get(new) != entry or any(pat in p for pat in rule.boundary_patterns for p in (old, new)):
                continue
            paired.update((old, new))
    return paired


def _ere(text: str) -> str:
    return re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", text)


def stale_hits(root: Path, move: Move, rule: Rule) -> list[str]:
    pattern = f"{_ere(move.from_dir.rstrip('/'))}(/|[^A-Za-z0-9_.-]|$)"
    out = _read(root, ["grep", "-l", "-E", "--untracked", "-e", pattern], ok=(0, 1))
    hits = out.decode("utf-8", "surrogateescape").splitlines()
    return sorted(
        h
        for h in hits
        if h not in move.kept_in and not any(h == r or (r.endswith("/") and h.startswith(r)) for r in rule.record_roots)
    )


def evaluate(root: Path, base: str, scope_rows: Iterable[Any]) -> tuple[list[str], list[str], list[str]]:
    moves = declared_moves(scope_rows)
    if not moves:
        return [], [], []
    notes: list[str] = []
    findings: list[str] = []
    try:
        rule = rule_at(root, base, notes)
        if rule is None:
            return [], notes, []
        dirs = [d for m in moves for d in (m.from_dir, m.to_dir)]
        before, after = tree_entries(root, base, dirs), worktree_entries(root, dirs)
        for move in moves:
            reason = refusal(move, rule, before, after)
            if reason:
                notes.append(
                    f"{KIND}: move {move.from_dir} -> {move.to_dir} refused ({reason}); its files need their own scope rows"
                )
                continue
            findings += [
                f"scope-boundary: {hit} still names the old folder {move.from_dir}; update it or list it in old_path_kept_in"
                for hit in stale_hits(root, move, rule)
            ]
        return sorted(pairs(before, after, moves, rule)), notes, findings
    except DirectoryMoveReadError as exc:
        return [], notes, [f"scope-boundary: {KIND} could not read git state, so no folder move is honoured: {exc}"]
