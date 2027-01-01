"""Why a skill, command or agent file classified as shipping cannot ship (rec-7850).

unshippable_prose(table, listed) judges each tracked file under .claude/skills/, .claude/commands/ and .claude/agents/
whose row is release_schema_defaults, paragraph by paragraph: the names shipped_contract.own_names refuses, a citation
of a decision that is no otl id, and the path of a tracked file outside ontheloop/ that does not ship and is no shipped
role's default place. `bin/venv-python -m <module>` passes where the module ships (Decision 292 cl.5 moves those calls
when otl has the verb). A folder, a placeholder path and a file named without its folder are not judged.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from pathlib import Path

import yaml

from scripts.checks.contracts import release_table
from scripts.checks.decisions.validate_shipped_decision_citations import citation_sites
from scripts.decisions.ids import load_id_grammar
from scripts.paths import ProjectPaths, current
from scripts.paths.roles import shipped_roles
from scripts.release import shipped_contract

PROSE_DIRS = (".claude/skills/", ".claude/commands/", ".claude/agents/")
GUIDANCE_NAMED = re.compile(r"\bontheloop/guidance/skills/[\w-]+\.md\b")
_SHIPS = "release_schema_defaults"
_MODULE_CALL = re.compile(r"(?<![\w./-])bin/venv-python -m ([\w.]+\w)")


def _project_root(paths: ProjectPaths | None) -> Path:
    return (paths if paths is not None else current()).project_root


def _ships(table: release_table.Table, path: str) -> bool:
    row = table.resolve(path)
    return row is not None and row.kind == "bucket" and row.bucket == _SHIPS


def _paragraphs(text: str) -> Iterator[tuple[int, str]]:
    """(first line, text) of each run of lines with something on them."""
    start, held = 0, []
    for number, line in enumerate([*text.split("\n"), ""], 1):
        if line.strip():
            start = start or number
            held.append(line)
        elif held:
            yield start, "\n".join(held)
            start, held = 0, []


def _own_paths(table: release_table.Table, listed: Iterable[str]) -> list[str]:
    """Tracked files an adopter does not get. A split row ships in part, as own_names has it for contracts."""
    defaults = {found.path for found in shipped_roles().roles.values()}
    out = []
    for path in listed:
        row = table.resolve(path)
        split = row is not None and row.kind == "split"
        if "/" in path and not path.startswith("ontheloop/") and path not in defaults:
            if not (split or shipped_contract._is_shipping(row)):
                out.append(path)
    return out


def _named_paths(text: str, own: list[str]) -> list[str]:
    """The own paths the text names in full, alone or straight after the project root."""
    out = []
    for path in own:
        if path in text:
            found = re.finditer(rf"{re.escape(path)}(?![\w/-]|\.\w)", text)
            before = (text[: match.start()] for match in found)
            if any(not re.search(r"[\w.-]$|/$", head) or shipped_contract._AT_ROOT.search(head) for head in before):
                out.append(path)
    return out


def _judged(name: str, text: str, table: release_table.Table, own: list[str], paths: ProjectPaths | None) -> list[str]:
    ids = load_id_grammar()
    out = []
    for first, paragraph in _paragraphs(text):
        said = _MODULE_CALL.sub(lambda call: call[1] if shipped_contract._code_ships(call[1], table) else call[0], paragraph)
        found = shipped_contract.own_names(yaml.safe_dump({first: said}), table, paths)
        out += [f"{name}:{entry}" for entry in found]
        out += [f"{name}:{first} names a file that does not ship ({path})" for path in _named_paths(said, own)]
        out += [
            f"{name}:{first + site.line - 1} cites a decision by no otl id ({site.spelled})"
            for site in citation_sites(name, paragraph, ids)
        ]
    return out


def unshippable_prose(table: release_table.Table, listed: Iterable[str], paths: ProjectPaths | None = None) -> list[str]:
    """Why each file of PROSE_DIRS classified as shipping cannot, one line per place. Never skips a file it cannot read."""
    tracked = list(listed)
    judged = [path for path in tracked if path.startswith(PROSE_DIRS) and _ships(table, path)]
    if not judged:
        return []
    own = _own_paths(table, tracked)
    out = []
    for name in judged:
        try:
            out += _judged(name, (_project_root(paths) / name).read_text(encoding="utf-8"), table, own, paths)
        except (OSError, UnicodeDecodeError) as exc:
            out.append(f"{name}: cannot be read ({exc})")
        except shipped_contract.NotShippable as exc:
            out.append(f"{name}: {exc}")
    return out
