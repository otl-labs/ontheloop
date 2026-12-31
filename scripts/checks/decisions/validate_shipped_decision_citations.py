"""New citations of this repository's decisions in text a release ships (rec-6735, Decision 294 clause 4).

In an adopter's repository dec means the adopter's own decision, so what a release ships names On The Loop's by otl id. The
text judged is what runs or is read there: a string of a Python module, and every line of another file. Comments and
docstrings are not judged (a build rewrites them, rec-7272), and neither is a citation a program builds at run time. A #
after white space inside a quoted string also ends the judged part of its line. docs/contracts/ is left out: the release
rewrites those files' citations to otl ids (scripts/release/shipped_contract.py), and validate_release_classification fails
one only when a citation has no otl form.

The count over the whole diff may not rise above the merge base's, so what stands today stays until its line is touched, and no
number is stored. A move between two shipping paths adds nothing, while text moved into a shipping path from one that does not
ship counts as new. A base file that does not parse is left out of the base count, so its head citations read as new, and the
finding names it. Both sides are judged with the head's classification, so a file whose row starts to ship is not judged
until it is edited (rec-7273).
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from scripts.checks import _common, registry
from scripts.checks.contracts import release_table
from scripts.decisions.citations import citations, unread_places
from scripts.decisions.ids import load_id_grammar
from scripts.paths import CONTRACTS_REL

_COMMENT = re.compile(r"(?:^|(?<=\s))#.*$", re.MULTILINE)
_NO_COMMENTS = (".md", ".json")
_ADDED, _DELETED = frozenset({"A", "??"}), "D"
FIX = (
    "write the otl form (otl-N is this repository's Decision N); what stood before may stay; comments, docstrings and "
    "citations built at run time are not judged; a move between shipping paths adds nothing, text moved in from a path that "
    "does not ship counts as new"
)


class Site(NamedTuple):
    line: int
    said: str
    spelled: str
    otl: str | None


def _texts(path: str, text: str) -> Iterator[tuple[int, str]]:
    """(first line, text) of each piece of a file that runs or is read. Raises SyntaxError or ValueError."""
    if not path.lower().endswith(".py"):
        whole = any(suffix in _NO_COMMENTS for suffix in Path(path.lower()).suffixes)
        yield 1, text if whole else _COMMENT.sub("", text)
        return
    tree = ast.parse(text)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(
            node, False
        ):
            docs.add(id(node.body[0].value))  # type: ignore[attr-defined]
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and id(node) not in docs:
            said = node.value
            yield node.lineno, said if isinstance(said, str) else said.decode("utf-8", "replace")


def citation_sites(path: str, text: str, grammar: re.Pattern[str]) -> list[Site]:
    """Every citation of a decision in the judged text of one file that is no otl id."""
    out = []
    for first, piece in _texts(path, text):
        said = piece.split("\n")
        rewritten, done = "", 0
        for found in citations(piece, grammar=grammar):
            at = piece.count("\n", 0, found.start)
            spelled = piece[found.start : found.end]
            out.append(Site(first + at, said[at].strip(), spelled, found.otl))
            # keeps each later line where it was, so an unread spelling is reported on its own line
            rewritten += piece[done : found.start] + found.otl + "\n" * (spelled.count("\n") - found.otl.count("\n"))
            done = found.end
        rewritten += piece[done:]
        for start, spelled in unread_places(rewritten):
            at = rewritten.count("\n", 0, start)
            out.append(Site(first + at, said[at].strip(), spelled, None))
    return sorted(out, key=lambda site: site.line)


def ships(table: release_table.Table, path: str) -> bool:
    row = table.resolve(path)
    return (
        row is not None
        and row.kind == "bucket"
        and row.bucket != release_table.REASONED
        and not path.startswith(CONTRACTS_REL)
    )


def _risen(before: list[Site], head: list[tuple[str, Site]]) -> list[str]:
    """The head's citations on lines the base does not hold."""
    left = Counter((site.said, site.spelled) for site in before)
    out = []
    for path, site in head:
        if left[site.said, site.spelled] > 0:
            left[site.said, site.spelled] -= 1
            continue
        remedy = f"-> {site.otl!r}" if site.otl else "has no otl form, reword it"
        out.append(f"{path}:{site.line} {site.spelled!r} {remedy}")
    return out


def _base_texts(tree: Path, base: str, paths: list[str]) -> dict[str, str]:
    """The base's text of each path that the base holds, through one git process."""
    if not paths:
        return {}
    asked = "".join(f"{base}:{path}\n" for path in paths).encode("utf-8")
    shown = _common.run(["git", "cat-file", "--batch"], cwd=str(tree), input=asked, capture_output=True)
    if shown.returncode != 0:
        raise RuntimeError(f"git cat-file failed: {shown.stderr.decode('utf-8', 'replace').strip()}")
    out, at, texts = shown.stdout, 0, {}
    for path in paths:
        end = out.index(b"\n", at)
        head, at = out[at:end], end + 1
        if head.endswith(b" missing"):
            continue
        size = int(head.rsplit(b" ", 1)[1])
        texts[path] = out[at : at + size].decode("utf-8-sig", "replace")
        at += size + 1
    return texts


def _refuse(failed: list[str], why: str) -> None:
    failed.append(f"shipped decision citations: {why}")
    registry.examined(0, unit="shipping_files")


@registry.register("validate_shipped_decision_citations", owner="platform")
def validate_shipped_decision_citations(failed: list[str], root: Path | None = None) -> None:
    """Fail when the diff's citations of a decision by dec or Decision N rise in files a release ships."""
    print("\n=== Shipped text adds no decision citation (rec-6735) ===")
    tree = Path(root) if root is not None else _common.ROOT
    try:
        base = _common.status_diff_base(root)
    except RuntimeError as exc:
        _refuse(failed, f"no usable base: {exc}")
        return
    if base is None:
        registry.skipped("no base ref resolves (neither the push-context base nor the merge base with origin/main)")
        return
    try:
        table = release_table.load(tree / release_table.CONTRACT_REL)
    except ValueError as exc:
        _refuse(failed, f"the release table does not load: {exc}")
        return
    grammar = load_id_grammar()
    changed = [(status, path) for status, path in _common.get_status_aware_diff(root) if ships(table, path)]
    head: list[tuple[str, Site]] = []
    unjudged: set[str] = set()
    for status, path in changed:
        if status != _DELETED:
            try:
                now = citation_sites(path, (tree / path).read_text(encoding="utf-8-sig", errors="replace"), grammar)
            except (OSError, SyntaxError, ValueError) as exc:
                why = "cannot be read" if isinstance(exc, OSError) else "does not parse"
                failed.append(f"shipped decision citations: {path} {why}: {exc}")
                unjudged.add(path)
                continue
            head += [(path, site) for site in now]
    before: list[Site] = []
    unparsed: list[str] = []
    wanted = [path for status, path in changed if status not in _ADDED and path not in unjudged]
    try:
        stood = _base_texts(tree, base, wanted) if head else {}
    except RuntimeError as exc:
        _refuse(failed, str(exc))
        return
    for path in wanted if head else []:
        if path not in stood:
            failed.append(f"shipped decision citations: {base}:{path} cannot be read")
            continue
        try:
            before += citation_sites(path, stood[path], grammar)
        except (SyntaxError, ValueError):
            unparsed.append(path)
    if len(head) > len(before):
        note = f" (the base of {', '.join(unparsed)} does not parse, so nothing there stands)" if unparsed else ""
        failed.append(
            f"shipped decision citations: this diff takes them from {len(before)} to {len(head)} "
            f"in files a release ships{note}: {'; '.join(_risen(before, head))}; {FIX}"
        )
    print(f"  {len(changed)} changed shipping file(s) judged; comments, docstrings and citations built at run time are not")
    registry.examined(len(changed), unit="shipping_files")
