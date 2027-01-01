"""What main says about a listed rec: the terms its text names, every file that still holds one, and whether a quote is there.

Pure and read-only: files are read as text, never imported or run (docs/contracts/recommendation-relevance.yaml
closing_list_answers).
"""

from __future__ import annotations

import ast
import io
import os
import re
import stat
import tokenize
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from scripts.closing_list.document import rules

MAX_FILE_BYTES = 2 * 1024 * 1024
_ID = re.compile(r"[a-z]{3}-\d+$")
_SPAN = re.compile(r"`([^`\n]+)`")
_NAME = re.compile(r"[A-Za-z0-9_./:-]*[A-Za-z0-9_]")
_PLAIN_WORD = re.compile(r"[A-Za-z]?[a-z]+(?:-[a-z]+)*")
_HASH_COMMENT = (".yaml", ".yml", ".sh", ".bash", ".cfg", ".ini", ".txt", ".tftpl", ".in", ".conf", ".env")
# A "#" starts a comment here even with no space before it.
_ANY_HASH = (".toml", ".tf", ".tfvars", ".hcl")
_SLASH_COMMENT = (".tf", ".tfvars", ".hcl")
_LINE_ONLY = {".sql": "--", ".js": "//", ".rs": "//"}
_OPENS_QUOTE = " \t[{(=:,;"
_BEFORE_COMMENT = " \t;|&()"


def read_text(root: Path, rel: str) -> str | None:
    """A regular file under root as text, else None; a link or a path out of root is None too."""
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..", ".git") for p in parts):
        return None
    path = root
    try:
        for part in parts:
            path = path / part
            if stat.S_ISLNK(os.lstat(path).st_mode):
                return None
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _python_code(lines: list[str]) -> list[str]:
    """The lines with comments and statement strings (docstrings) blanked; a file that does not parse is all blank."""
    text = "\n".join(lines)
    docs: set[int] = set()
    comments: dict[int, int] = {}
    try:
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Expr) and (
                isinstance(node.value, ast.JoinedStr)
                or (isinstance(node.value, ast.Constant) and isinstance(node.value.value, (str, bytes)))
            ):
                docs.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                comments[token.start[0]] = token.start[1]
    except (SyntaxError, ValueError, RecursionError, MemoryError, tokenize.TokenError):
        return [""] * len(lines)
    return ["" if n in docs else line[: comments[n]] if n in comments else line for n, line in enumerate(lines, start=1)]


def _uncommented(line: str, any_hash: bool, slashes: bool) -> str:
    """The line up to its comment. A mark inside a quoted string is no comment, unless the quote never closes."""
    quote = ""
    at = 0
    while at < len(line):
        char = line[at]
        if quote:
            if char == "\\" and quote == '"':
                at += 1
            elif char == quote:
                quote = ""
        elif char in "\"'" and (at == 0 or line[at - 1] in _OPENS_QUOTE) and line.find(char, at + 1) >= 0:
            quote = char
        elif (char == "#" and (any_hash or at == 0 or line[at - 1] in _BEFORE_COMMENT)) or (
            slashes and line.startswith("//", at)
        ):
            return line[:at]
        at += 1
    return line


@lru_cache(maxsize=256)
def code_lines(rel: str, text: str) -> tuple[str, ...]:
    """The file's lines with comments and docstrings blanked, so a mention in one is no evidence."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    name = rel.rpartition("/")[2].lower()
    suffix = "." + name.rpartition(".")[2] if "." in name else ""
    if suffix in (".py", ".pyi"):
        return tuple(_python_code(lines))
    if suffix in _LINE_ONLY:
        return tuple("" if line.lstrip().startswith(_LINE_ONLY[suffix]) else line for line in lines)
    if suffix in _HASH_COMMENT + _ANY_HASH or not suffix or name.startswith((".", "dockerfile")):
        return tuple(_uncommented(line, suffix in _ANY_HASH, suffix in _SLASH_COMMENT) for line in lines)
    return tuple(lines)


def _squash(value: str) -> str:
    return " ".join(value.split())


def is_history(rel: str) -> bool:
    return rel.startswith(tuple(rules()["answers"]["history"]))


def quote_found(root: Path, rel: str, line: int, quote: str) -> bool:
    """True when the quote stands on that line of main, or within the slack of it, outside comments and history."""
    limits = rules()["answers"]["evidence"]
    wanted = _squash(quote)
    if line < 1 or len(wanted) < limits["min_quote_chars"] or is_history(rel):
        return False
    text = read_text(root, rel)
    if text is None:
        return False
    lines = code_lines(rel, text)
    first = max(1, line - limits["line_slack"])
    return any(wanted in _squash(row) for row in lines[first - 1 : line + limits["line_slack"]])


def terms_of(title: str, file: str, context: str) -> list[str]:
    """The names a rec's text uses for its subject: its file, then code spans and code-shaped words, in reading order."""
    limits = rules()["answers"]["gone"]
    found: dict[str, None] = {}
    whole = f"{title}\n{context}"
    spans = [n for s in _SPAN.findall(whole) for n in _NAME.findall(s)]
    words = [n for n in _NAME.findall(_SPAN.sub(" ", whole)) if not _PLAIN_WORD.fullmatch(n)]
    for raw in [file.split(":")[0].strip(), *spans, *words]:
        term = raw.strip(".:-/")
        if len(term) >= limits["min_term_chars"] and re.search("[A-Za-z]{3}", term) and not _ID.match(term):
            found.setdefault(term)
    return list(found)[: limits["max_terms"]]


def other_forms(terms: Iterable[str]) -> list[str]:
    """The other ways code names a Python file that a rec names by path: its module path and its file name."""
    out: list[str] = []
    for term in terms:
        if "/" in term and term.endswith(".py"):
            stem = term[:-3]
            out += [stem.replace("/", "."), stem.rpartition("/")[2]]
    limit = rules()["answers"]["gone"]["min_term_chars"]
    return [t for t in dict.fromkeys(out) if len(t) >= limit]


def files_naming(root: Path, terms: Iterable[str]) -> dict[str, dict[str, tuple[int, str]]]:
    """{term: {file outside history: (its first line that names the term, that line)}} over one walk of main."""
    wanted = list(dict.fromkeys(terms))
    out: dict[str, dict[str, tuple[int, str]]] = {t: {} for t in wanted}
    if not wanted:
        return out
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != ".git" and not os.path.islink(os.path.join(current, d)))
        for name in sorted(names):
            rel = (Path(current) / name).relative_to(root).as_posix()
            text = None if is_history(rel) else read_text(root, rel)
            if text is None:
                continue
            for term in wanted:
                at = text.find(term)
                if at >= 0 or term in rel:
                    number = text.count("\n", 0, at) + 1 if at >= 0 else 1
                    out[term][rel] = (number, text.split("\n")[number - 1].strip()[:200])
    return out


def counted(hits: dict[str, dict[str, tuple[int, str]]]) -> dict[str, dict[str, tuple[int, str]]]:
    """The terms that can show a subject is gone: a name that very many files hold says nothing about one subject."""
    limit = rules()["answers"]["gone"]["common_after_files"]
    return {t: files for t, files in hits.items() if len(files) <= limit}
