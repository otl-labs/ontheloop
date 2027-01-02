"""The code_reviewer reference_hits provider: every file and line that names what the change touches (rec-5724).

Pure and read-only: the head snapshot is walked and read as bytes, never imported, executed or installed. Terms are each
changed path, the import name of a changed .py under one of the caller's source roots (main's list, never the head's), and
each top-level or class-level def or class name in a changed .py that the change edits or removes. One whole-tree pass
matches the escaped terms as whole words, and counts `from package import module` as naming package.module. Past MAX_TERMS
the RANKS order says which terms are kept, terms_not_searched counts the rest by kind, and each term is one line of the
JSON, because read_input serves whole lines.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import stat
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.checks._source_roots import SourceRoot, path_to_module, prefixes
from scripts.personas import persona_index

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_HITS_PER_TERM = 50
MAX_TERMS = 150
MIN_NAME = 5
PER_FILE_KEPT = 3
AFTER_SOURCE = ("tests/", ".github/")
PLANS = persona_index.rel("plans")
BUNDLE_HEADER = re.compile(r"^=== (.+) ===$", re.MULTILINE)
WORD = r"A-Za-z0-9_"
RANKS = (
    "name removed from a file that stays",
    "file gone",
    "name edited",
    "file modified",
    "file added",
    "name gone with its file",
    "name added",
)


def _priority(path: str, folders: tuple[str, ...]) -> int:
    if path.startswith(PLANS):
        return len(folders) + 1
    for rank, prefix in enumerate(folders):
        if path.startswith(prefix):
            return rank
    return len(folders)


def _defs(tree: ast.AST) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []

    def span(node: Any) -> tuple[int, int]:
        start = min([node.lineno, *[d.lineno for d in node.decorator_list]])
        return start, int(node.end_lineno or node.lineno)

    def take(body: list[ast.stmt], nested: bool) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                start, end = span(node)
                out.append((node.name, start, end))
                if isinstance(node, ast.ClassDef) and not nested:
                    take(node.body, True)

    take(getattr(tree, "body", []), False)
    return out


def _tree(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _parse(text: str | None) -> list[tuple[str, int, int]] | None:
    tree = None if text is None else _tree(text)
    return None if tree is None else _defs(tree)


def _changed_head_lines(old: str | None, new: str) -> set[int]:
    if old is None:
        return set(range(1, new.count("\n") + 2))
    matcher = difflib.SequenceMatcher(None, old.split("\n"), new.split("\n"), autojunk=False)
    lines: set[int] = set()
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            lines.update(range(j1 + 1, j2 + 1))
    return lines


def _read_text(path: Path) -> str | None:
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES or b"\x00" in data[:8192]:
            return None
        return data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _terms(
    root: Path, files: list[dict[str, Any]], merge_base_texts: dict[str, Any], roots: tuple[SourceRoot, ...]
) -> tuple[list[tuple[str, str, str]], dict[str, int]]:
    """(the terms to search, in the order found; how many of each kind are left out)."""
    terms: dict[str, tuple[str, str]] = {}
    ranks: dict[str, int] = {}

    def add(term: str, kind: str, source: str, rank: str) -> None:
        if term and term not in terms:
            terms[term] = (kind, source)
        ranks[term] = min(RANKS.index(rank), ranks.get(term, len(RANKS)))

    for item in files:
        path = str(item["filename"])
        rank = {"removed": "file gone", "added": "file added"}.get(item["status"], "file modified")
        add(path, "path", path, rank)
        if item.get("previous_filename"):
            add(str(item["previous_filename"]), "path", str(item["previous_filename"]), "file gone")
        module = path_to_module(path, roots)
        if module:
            add(module, "module", path, rank)
    for item in files:
        path = str(item["filename"])
        if not path.endswith(".py"):
            continue
        head_text = None if item["status"] == "removed" else _read_text(root / path)
        old = merge_base_texts.get(item.get("previous_filename") or path)
        old = old if isinstance(old, str) else None
        head_defs = _parse(head_text) or []
        old_defs = _parse(old) or []
        names_at_head = {name for name, _, _ in head_defs}
        names_at_base = {name for name, _, _ in old_defs}
        edited = _changed_head_lines(old, head_text) if head_text is not None else set()
        for name, start, end in head_defs:
            if any(start <= line <= end for line in edited):
                add(name, "symbol", path, "name edited" if name in names_at_base else "name added")
        gone = "name gone with its file" if item["status"] == "removed" else "name removed from a file that stays"
        for name, _, _ in old_defs:
            if name not in names_at_head:
                add(name, "removed_symbol", path, gone)
    kept = [(t, k, s) for t, (k, s) in terms.items() if k in ("path", "module") or _name_ok(t)]
    searched = {t for t, _, _ in sorted(kept, key=lambda term: ranks[term[0]])[:MAX_TERMS]}
    left_out = Counter(k for t, k, _ in kept if t not in searched)
    return [term for term in kept if term[0] in searched], dict(left_out)


def _name_ok(name: str) -> bool:
    return len(name) >= MIN_NAME and not (name.startswith("__") and name.endswith("__"))


def _rank(per_file: dict[str, list[int]], folders: tuple[str, ...]) -> list[tuple[str, int]]:
    ordered = sorted(per_file, key=lambda p: (_priority(p, folders), p))
    out: list[tuple[str, int]] = []
    for depth in range(PER_FILE_KEPT):
        for path in ordered:
            if depth < len(per_file[path]):
                out.append((path, per_file[path][depth]))
    return out


def _whole_words(words: list[str]) -> re.Pattern[str]:
    return re.compile(f"(?<![{WORD}])(?:" + "|".join(re.escape(w) for w in words) + f")(?![{WORD}])")


def _from_imports(rel: str, text: str, modules: set[str], roots: tuple[SourceRoot, ...]) -> dict[int, set[str]]:
    """{line: the searched modules it imports as `from package import module`}; a relative import needs a source root."""
    own = (path_to_module(rel, roots) or "").split(".")
    package = own if rel.endswith("/__init__.py") else own[:-1]
    found: dict[int, set[str]] = {}
    for node in ast.walk(_tree(text) or ast.Module([], [])):
        if isinstance(node, ast.ImportFrom) and node.level <= len(package):
            base = package[: len(package) - node.level + 1] if node.level else []
            prefix = ".".join([*base, *([node.module] if node.module else [])])
            for alias in node.names:
                if f"{prefix}.{alias.name}" in modules:
                    found.setdefault(alias.lineno, set()).add(f"{prefix}.{alias.name}")
    return found


def reference_hits(
    root: Path,
    files: list[dict[str, Any]],
    merge_base_texts: dict[str, Any],
    review_scope_files: str,
    roots: tuple[SourceRoot, ...],
    plan_path: str | None = None,
) -> str:
    terms, left_out = _terms(root, files, merge_base_texts, roots)
    folders = (*prefixes(roots), *AFTER_SOURCE)
    in_bundle = set(BUNDLE_HEADER.findall(review_scope_files))
    found: dict[str, dict[str, list[int]]] = {t: {} for t, _, _ in terms}
    totals: dict[str, int] = dict.fromkeys(found, 0)
    scanned = skipped = 0
    if terms:
        ordered = sorted((t for t, _, _ in terms), key=len, reverse=True)
        combined = _whole_words(ordered)
        modules = {t for t, kind, _ in terms if kind == "module" and "." in t}
        last_names = _whole_words([m.rpartition(".")[2] for m in modules])
        for current, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d != ".git" and not os.path.islink(os.path.join(current, d)))
            for name in sorted(names):
                full = Path(current) / name
                rel = full.relative_to(root).as_posix()
                if rel == plan_path:
                    skipped += 1
                    continue
                text = _read_text(full)
                if text is None:
                    skipped += 1
                    continue
                scanned += 1
                parse = modules and rel.endswith(".py") and last_names.search(text)
                imported = _from_imports(rel, text, modules, roots) if parse else {}
                if not imported and not combined.search(text):
                    continue
                for number, line in enumerate(text.split("\n"), 1):
                    for match in set(combined.findall(line)) | imported.get(number, set()):
                        totals[match] += 1
                        lines = found[match].setdefault(rel, [])
                        if len(lines) < PER_FILE_KEPT:
                            lines.append(number)
    out_terms = []
    for term, kind, source in terms:
        ranked = _rank(found[term], folders)
        shown = ranked[:MAX_HITS_PER_TERM]
        out_terms.append(
            {
                "term": term,
                "kind": kind,
                "source": source,
                "hits": [{"path": p, "line": n, "in_bundle": p in in_bundle} for p, n in shown],
                "truncated": totals[term] > len(shown),
            }
        )
    head = json.dumps({"files_scanned": scanned, "files_skipped": skipped, "terms_not_searched": left_out}, sort_keys=True)
    rows = ",\n".join(json.dumps(term, sort_keys=True) for term in out_terms)
    return f'{head[:-1]}, "terms": [\n{rows}\n]}}'
