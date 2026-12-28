"""What a release says about decisions: two checks, both read against the release classification table.

validate_tier_b_membership: the committed list of decisions a release ships matches its sources, and no shipping check
newly stays undeclared.

validate_decision_id_patterns: no shipping module spells a dec id pattern of its own (Decision 294 clause 7). A pattern is a
string that holds the word dec in any case, a hyphen (alone or in a character class, optional or not) and then, past
brackets, group marks, leading zeros and blank or sign classes, a digit class: dec-\\d+, dec-0*(\\d+), [Dd]ec-?[0-9]+.
A bytes string counts; an f-string is read whole, a value in it standing for nothing. Not seen: docstrings and comments,
a pattern joined with + or passed in pieces, a hand strip of the prefix, the plan token dec:N, prose "Decision N", a file
that is not Python.
A row that names a bucket the table does not define is validate_release_classification's to fail.
"""

from __future__ import annotations

import ast
import re

import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import release_table
from scripts.checks.decisions import tier_b_membership as membership

_LABEL = "Tier B membership"
_ID_LABEL = "Decision id patterns"
FIX_THE_SOURCE = "restore or repair that file"
READ_IT_THROUGH_THE_PARSER = "build it from scripts.decisions.ids.DEC_ID_TEXT and read the number with dec_number"
# The parser, its citation finder and the one spelling they share.
PARSER = frozenset({"scripts/decisions/ids.py", "scripts/decisions/citations.py", "src/decision_id.py"})
# The marker guard keeps a spelling of its own: it can import neither. The graduated check schedule-removal-tightening-free
# caps an import closure it sits in at 12 modules, all taken. test_ids_one_reader.py holds its spelling to the shared one.
OWN_SPELLING = frozenset({"scripts/checks/_marker_guard.py"})
_ID_PATTERN = re.compile(
    r"(?:(?<![A-Za-z])|(?<=\\[A-Za-z]))(?:\[[dD]{2}\]|[dD])[eE][cC]\)?"  # dec in any case; codec- is another word
    r"(?:\\?-|\[[^\]]*-[^\]]*\]|\(-\))(?:\?|\{1\})?"  # the hyphen
    r"(?:\(\?P<\w+>|\(\?[aiLmsux-]*:|\(\?<?[=!]|[()]|(?:0|\[0\])(?:[*+?]|\{[\d,]+\})?|\||\\s[*+?]?|\[\+\][*?]?)*"
    r"(?:\\d|\[(?:0-9|1-9|\\d))"
)


def _base_undeclared(base_text: str | None) -> tuple[frozenset[str] | None, str]:
    """The base list's undeclared checks, or None and why it cannot be compared."""
    text = base_text
    if text is None:
        base = _common.status_diff_base()
        if base is None:
            return None, "no diff base"
        shown = _common.run(
            ["git", "show", f"{base}:{membership.LIST_REL}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=_common.ROOT,
        )
        if shown.returncode != 0:
            return None, "list absent at base"
        text = shown.stdout
    try:
        rows = yaml.safe_load(text)["undeclared"]
        return frozenset(str(r) for r in rows), ""
    except (yaml.YAMLError, KeyError, TypeError):
        return None, "base list does not parse"


@registry.register("validate_tier_b_membership", owner="platform")
def validate_tier_b_membership(failed: list[str], base_text: str | None = None) -> None:
    print("\n=== Decisions a release ships ===")
    try:
        document, problems = membership.current()
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        detail = f"a source cannot be read ({type(exc).__name__}: {exc})"
        registry.skipped(detail)
        failed.append(f"{_LABEL}: {detail}; {FIX_THE_SOURCE}")
        return
    target = _common.ROOT / membership.LIST_REL
    committed = target.read_text(encoding="utf-8") if target.exists() else None
    if not problems and committed != membership.render(document):
        problems.append(f"{membership.LIST_REL} is stale: run {membership.REGENERATE}")
    before, why = _base_undeclared(base_text)
    if before is None:
        print(f"  NOTE: undeclared comparison skipped ({why})")
    else:
        for name in sorted(set(document["undeclared"]) - before):
            problems.append(f"{name} ships but does not declare what it enforces: add @enforces(..., why=...)")
    registry.examined(len(document["decisions"]) + len(document["undeclared"]), unit="decisions and undeclared checks")
    failed.extend(f"{_LABEL}: {problem}" for problem in problems)
    if not problems:
        print(f"  PASS: {len(document['decisions'])} decisions, {len(document['undeclared'])} checks undeclared")


def id_patterns(text: str) -> list[int]:
    """The lines of a module's source on which a string spells a dec id pattern; raises SyntaxError or ValueError."""
    tree = ast.parse(text)
    inside: set[ast.AST] = set()
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            inside.update(node.values)
            spelled = "".join(str(v.value) for v in node.values if isinstance(v, ast.Constant))
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            inside.add(node.value)
            continue
        elif isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and node not in inside:
            spelled = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
        else:
            continue
        if _ID_PATTERN.search(spelled):
            found.add(node.lineno)
    return sorted(found)


def _shipping_modules(table: release_table.Table) -> list[str]:
    ships = membership.shipping_buckets(table)
    out = []
    for path in release_table.tracked_paths():
        row = table.resolve(path) if path.endswith(".py") and path not in PARSER | OWN_SPELLING else None
        if row is not None and ships & {*row.parts, row.bucket} and (_common.ROOT / path).is_file():
            out.append(path)
    return out


@registry.register("validate_decision_id_patterns", owner="platform")
def validate_decision_id_patterns(failed: list[str]) -> None:
    print("\n=== Decision ids are read by one parser ===")
    try:
        modules = _shipping_modules(release_table.load())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        detail = f"the shipping modules cannot be listed ({type(exc).__name__}: {exc})"
        registry.skipped(detail)
        failed.append(f"{_ID_LABEL}: {detail}; {FIX_THE_SOURCE}")
        return
    problems = []
    for path in modules:
        try:
            text = (_common.ROOT / path).read_text(encoding="utf-8")
            lines = id_patterns(text) if "dec" in text else []
        except (OSError, SyntaxError, ValueError) as exc:
            problems.append(f"{path} cannot be read ({type(exc).__name__}); {FIX_THE_SOURCE}")
            continue
        problems += [f"{path}:{line} spells a dec id pattern; {READ_IT_THROUGH_THE_PARSER}" for line in lines]
    registry.examined(len(modules), unit="shipping modules")
    failed.extend(f"{_ID_LABEL}: {problem}" for problem in problems)
    if not problems:
        print(f"  PASS: {len(modules)} shipping modules hold no dec id pattern of their own")
