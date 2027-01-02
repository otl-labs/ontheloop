"""Glossary check (Decision 240): shape of docs/contracts/glossary.yaml, its guidance projection, and three text legs.

SHAPE: the contract's keys, the reserved terms, the relative words, the read_as pointer and the ambient pointer in
docs/AGENTS.md; and in the file of role glossary_read_as, the identifiers, the read_as rows, records, note and
roster, and an amendment_log whose rows state a date and a summary. GUIDANCE: get_rec_write_guidance() carries the
contract's terms and say_instead values. When both are clean, three legs run and none gates another. NOTE: each Decision
in read_as.noted_decisions carries the reads-through note.
WHOLE-FILE: no live governed file (the lint pathspecs minus read_as.records) uses "platform" or "product" unqualified.
LINT: a governed line added on this branch (never text already on the base) fails the same rule. The token rule and span
exemptions live in _glossary_words, shared with the rec portal; the first two legs' helpers live in _glossary_stock.
Whatever those legs find, a change of the glossary_read_as file since the diff base needs its own new amendment_log row.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import _amendment_retention, _glossary_words
from scripts.checks.contracts._glossary_stock import live_hits, unnoted
from scripts.decisions.ids import BadDecisionId, parse_decision_id
from scripts.ops_portal.rec_write_guidance import get_rec_write_guidance
from scripts.paths import CONTRACTS_REL, contract_rel, current, role_rel

_CONTRACT = "glossary.yaml"
_LABEL = "Glossary"
_TOP_KEYS = frozenset({"contract", "amendment_log", "terms", "relative_words", "read_as", "anti_patterns"})
_ROWS_KEYS = frozenset({"amendment_log", "identifiers", "read_as"})
_POINTER_KEYS = frozenset({"home", "rule"})
_TERM_KEYS = (
    "on_the_loop",
    "on_the_loop_labs",
    "core",
    "paid_service",
    "this_repository",
    "release",
    "deployment",
    "operator_deployment",
    "operator",
    "adopter",
    "customer",
    "user",
    "project",
    "adopter_product",
    "plan_agent",
    "implement_agent",
    "plan_critic",
    "decision_scout",
    "code_reviewer",
)
_TERM_FIELDS = ("written", "reserved_meaning", "do_not_use_for")


def _extra_pathspecs() -> tuple[str, ...]:
    return (".claude/agents/**/*.md", ".github/prompts/**/*.md", role_rel("audit_prompts") + "*.md")


def _record_files() -> frozenset[str]:
    return frozenset(role_rel(n) for n in ("decisions", "decisions_archive", "roadmap", "roadmap_archive"))


def _record_dirs() -> tuple[str, ...]:
    return (role_rel("plans"), role_rel("audit_prompts"))


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_ISO_DATE = "[0-9]{4}-[0-9]{2}-[0-9]{2}"
_FILLS = {"NNN": "[0-9]+", "{{N}}": "[0-9]+", "DATE": _ISO_DATE, "{{DATE}}": _ISO_DATE, "YYYY-MM-DD": _ISO_DATE}
_PLACEHOLDER = re.compile(r"\{\{N\}\}|\{\{DATE\}\}|\bNNN\b|\bDATE\b|\bYYYY-MM-DD\b|\b[0-9]{4}-MM-DD\b")
_PlanText = tuple[set[str], list[re.Pattern[str]]]


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


class _BadDocument(ValueError):
    """A document beside the two glossary files that does not decode; its args are the path and the cause."""


def _document(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise _BadDocument(str(path), str(exc)) from exc


def _contract_shape(data: dict[str, Any], root: Path) -> list[str]:
    out: list[str] = []
    if set(data) != _TOP_KEYS:
        out.append(f"top-level keys {sorted(data)} differ from {sorted(_TOP_KEYS)}")
    contract = data.get("contract") or {}
    if contract.get("subject") != "glossary":
        out.append("contract.subject is not glossary")
    if (contract.get("evaluator") or {}).get("check") != "validate_glossary":
        out.append("contract.evaluator.check is not validate_glossary")
    out += _ratified(str(contract.get("ratified_via", "")), root)
    out += _terms(data.get("terms") or {})
    out += _relative(data)
    pointed = data.get("read_as") or {}
    if set(pointed) != _POINTER_KEYS or not _text(pointed.get("rule")) or pointed.get("home") != "path role glossary_read_as":
        out.append("read_as holds only rule and home, and home names path role glossary_read_as")
    pointer = root / role_rel("docs_agents_md")
    if not pointer.is_file() or contract_rel("glossary.yaml") not in _document(pointer):
        out.append("docs/AGENTS.md does not name docs/contracts/glossary.yaml (the ambient pointer)")
    return out


def _rows_shape(rows: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if set(rows) != _ROWS_KEYS:
        out.append(f"{role_rel('glossary_read_as')} keys {sorted(rows)} differ from {sorted(_ROWS_KEYS)}")
    log = rows.get("amendment_log")
    if not isinstance(log, list) or not all(map(_amendment_retention._stated, log)):
        out.append(f"{role_rel('glossary_read_as')} amendment_log must be a list of rows that state a date and a summary")
    return out + _identifiers(rows) + _read_as(rows.get("read_as") or {})


def _ratifier(via: str) -> int | None:
    """The number of the Decision a ratified_via value opens with, spelled either way."""
    try:
        return parse_decision_id(via.partition(" / ")[0], legacy=True).number
    except BadDecisionId:
        return None


def _ratified(via: str, root: Path) -> list[str]:
    number = _ratifier(via)
    header = rf"^## Decision {number}:" if number else ""
    for rel in (role_rel("decisions"), role_rel("decisions_archive")):
        path = root / rel
        if header and path.is_file() and re.search(header, _document(path), re.MULTILINE):
            return []
    return [f"contract.ratified_via {via!r} names no existing Decision header"]


def _terms(terms: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if set(terms) != set(_TERM_KEYS):
        out.append(f"terms keys differ from the reserved names: {sorted(set(terms) ^ set(_TERM_KEYS))}")
    seen: set[str] = set()
    for key, term in terms.items():
        term = term if isinstance(term, dict) else {}
        out += [f"term {key}: {field} is missing or empty" for field in _TERM_FIELDS if not _text(term.get(field))]
        written = str(term.get("written", "")).lower()
        if written in seen:
            out.append(f"term {key}: written {written!r} duplicates another term ignoring case")
        seen.add(written)
    return out


def _relative(data: dict[str, Any]) -> list[str]:
    block = data.get("relative_words") or {}
    out = [f"relative_words.{k} is missing or empty" for k in ("rule", "identifiers") if not _text(block.get(k))]
    out += [
        f"relative_words.{word}.say_instead is missing or empty"
        for word in ("platform", "product")
        if not _text((block.get(word) or {}).get("say_instead"))
    ]
    return out


def _identifiers(rows: dict[str, Any]) -> list[str]:
    listed, known = rows.get("identifiers"), _glossary_words.identifiers(rows)
    if not isinstance(listed, list):
        return ["identifiers must be a list of names"]
    out = [f"identifiers lacks {need}" for need in ("agent-platform-*", "platform-security-*") if need not in known]
    out += [
        f"identifiers entry {entry!r} is refused: platform or product stands inside a longer name, not alone before a wildcard"
        for entry in listed
        if entry not in known
    ]
    return out + [f"identifiers lists {name!r} more than once" for name in dict.fromkeys(known) if known.count(name) > 1]


def _read_as(block: dict[str, Any]) -> list[str]:
    out = [] if _text(block.get("rule")) else ["read_as.rule is missing or empty"]
    phrases: set[str] = set()
    for i, row in enumerate(block.get("rows") or []):
        row = row if isinstance(row, dict) else {}
        out += [f"read_as row {i}: {k} is missing or empty" for k in ("phrase", "where", "reads_as") if not _text(row.get(k))]
        phrase = str(row.get("phrase", ""))
        if phrase in phrases:
            out.append(f"read_as row {i}: phrase {phrase!r} is duplicated")
        phrases.add(phrase)
    if not block.get("rows"):
        out.append("read_as.rows is missing or empty")
    return out + _stock(block)


def _stock(block: dict[str, Any]) -> list[str]:
    out: list[str] = []
    roster = block.get("noted_decisions")
    ints = isinstance(roster, list) and all(isinstance(n, int) and not isinstance(n, bool) for n in roster)
    if not (ints and roster and len(set(roster)) == len(roster) and all(n < 240 for n in roster)):
        out.append("read_as.noted_decisions must be a non-empty list of distinct integers below 240")
    note = str(block.get("note") or "")
    if not (note.startswith("> **Update (") and "DATE" in note):
        out.append("read_as.note must start with > **Update ( and carry the literal DATE")
    out += [
        f"read_as.records entry {entry} lies outside the record classes"
        for entry in block.get("records") or []
        if not (isinstance(entry, str) and (entry in _record_files() or entry.startswith(_record_dirs())))
    ]
    return out


def _guidance(data: dict[str, Any], path: Path) -> list[str]:
    entry = get_rec_write_guidance(glossary_path=path).get("glossary")
    if entry is None:
        return ["get_rec_write_guidance() carries no glossary entry"]
    out: list[str] = []
    if set(entry.get("terms", {})) != set(data["terms"]):
        out.append("guidance glossary terms differ from the contract's")
    for word in ("platform", "product"):
        if entry.get("relative_words", {}).get(word) != data["relative_words"][word]["say_instead"]:
            out.append(f"guidance glossary say_instead for {word} differs from the contract's")
    return out


def _git(root: Path, *args: str) -> str:
    result = _common.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=root)
    return result.stdout if result.returncode == 0 else ""


def _pathspecs(root: Path) -> list[str]:
    arch = yaml.safe_load((root / contract_rel("instruction-architecture.yaml")).read_text(encoding="utf-8"))
    globs = [g for layer in arch["layers"] for g in layer.get("content_locations", [])]
    globs += [f"{CONTRACTS_REL}/**/*.yaml", role_rel("decisions"), role_rel("plans") + "PLAN-*.yaml", *_extra_pathspecs()]
    return [*(f":(glob){g}" for g in dict.fromkeys(globs)), f":(glob,exclude){contract_rel('glossary.yaml')}"]


def _added_lines(root: Path, base: str, specs: list[str]) -> tuple[list[tuple[str, int, str]], set[str]]:
    """(path, 1-based line, text) of every added governed line, and the stripped text of every removed one."""
    added: list[tuple[str, int, str]] = []
    removed: set[str] = set()
    path, number = "", 0
    for line in _git(root, "diff", "-U0", "--no-color", "--no-renames", base, "--", *specs).splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif (hunk := _HUNK.match(line)) is not None:
            number = int(hunk.group(1))
        elif line.startswith("+") and path:
            added.append((path, number, line[1:]))
            number += 1
        elif line.startswith("-") and not line.startswith("--- "):
            removed.add(line[1:].strip())
    for name in _git(root, "ls-files", "--others", "--exclude-standard", "--", *specs).split():
        for i, text in enumerate((root / name).read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            added.append((name, i, text))
    return added, removed


def _defining_range(root: Path, via: str, added: list[tuple[str, int, str]]) -> range:
    ratifier = _ratifier(via)
    path = root / role_rel("decisions")
    if ratifier is None or not path.is_file():
        return range(0)
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next((i for i, t in enumerate(lines, 1) if t.startswith(f"## Decision {ratifier}:")), 0)
    if not start or (role_rel("decisions"), start) not in {(p, n) for p, n, _ in added}:
        return range(0)
    end = next((i for i in range(start + 1, len(lines) + 1) if lines[i - 1].startswith("## Decision ")), len(lines) + 1)
    return range(start, end)


def _filled(token: str) -> str:
    """What the build writes for a placeholder: a Decision number or an ISO date; <year>-MM-DD keeps the plan's year."""
    return _FILLS[token] if token in _FILLS else token[:4] + "-[0-9]{2}-[0-9]{2}"


def _template(line: str) -> re.Pattern[str]:
    """A plan line as the build writes it after substitution: one value per distinct placeholder, the rest verbatim."""
    parts: list[str] = []
    groups: dict[str, str] = {}
    at = 0
    for found in _PLACEHOLDER.finditer(line):
        token = found.group()
        parts.append(re.escape(line[at : found.start()]))
        if token in groups:
            parts.append(f"(?P={groups[token]})")
        else:
            groups[token] = f"p{len(groups)}"
            parts.append(f"(?P<{groups[token]}>{_filled(token)})")
        at = found.end()
    parts.append(re.escape(line[at:]))
    return re.compile("".join(parts))


def _plan_lines_at(root: Path, base: str) -> _PlanText:
    """Approved plan text on the base: exact lines, and templates for the lines that carry a placeholder."""
    out = _git(root, "grep", "-h", "-I", "-i", "-E", "platform|product", base, "--", f":(glob){role_rel('plans')}PLAN-*.yaml")
    lines = {line.strip() for line in out.splitlines()}
    return lines, [_template(line) for line in lines if _PLACEHOLDER.search(line)]


def _in_plan(text: str, plan: _PlanText) -> bool:
    lines, templates = plan
    return text in lines or any(t.fullmatch(text) for t in templates)


def _lint(data: dict[str, Any], root: Path, base: str) -> tuple[list[str], int]:
    added, removed = _added_lines(root, base, _pathspecs(root))
    known = _glossary_words.identifiers(data)
    defining = _defining_range(root, str(data["contract"]["ratified_via"]), added)
    plan: _PlanText | None = None
    out: list[str] = []
    for path, number, text in added:
        uses = _glossary_words.unqualified_uses(text, yaml_keys=path.endswith(".yaml"), identifiers=known)
        if not uses or text.strip() in removed:
            continue
        if path == role_rel("decisions") and number in defining:
            continue
        if not path.startswith(role_rel("plans")):
            plan = _plan_lines_at(root, base) if plan is None else plan
            if _in_plan(text.strip(), plan):
                continue
        for _, word in uses:
            hint = _glossary_words.say_instead(word, data)
            out.append(
                f'{path}:{number}: unqualified "{word}" -- say instead: {hint}, or quote it if it is not the relative word'
            )
    return out, len(added)


@registry.register("validate_glossary", owner="platform")
def validate_glossary(failed: list[str], root: Path | None = None) -> None:
    """Fail if the glossary is malformed, a roster Decision lacks its note, a live or added line uses a word, or the
    glossary_read_as file changed with no new amendment_log row."""
    print("\n=== Glossary (glossary.yaml) ===")
    base_dir = root if root is not None else current().project_root
    path, rows_rel = base_dir / contract_rel(_CONTRACT), role_rel("glossary_read_as")
    reading = str(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        findings = _contract_shape(data, base_dir)
        reading = str(base_dir / rows_rel)
        rows_text = Path(reading).read_text(encoding="utf-8")
        rows = yaml.safe_load(rows_text)
        findings += _rows_shape(rows)
        if not findings:
            data = {**data, "read_as": rows["read_as"], "identifiers": rows["identifiers"]}
            reading = "get_rec_write_guidance()"
            findings += _guidance(data, path)
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError, ValueError) as exc:
        failed.append(_LABEL)
        reading, cause = exc.args if isinstance(exc, _BadDocument) else (reading, exc)
        print(f"  FAIL: {reading}: {cause}")
        registry.skipped(f"{Path(reading).name} not loadable")
        return
    items = noted = scanned = files = 0
    clean = not findings
    if clean:
        noted = len(data["read_as"]["noted_decisions"])
        items = len(data["terms"]) + len(data["read_as"]["rows"]) + noted
        findings += unnoted(base_dir, data)
        plan = _plan_lines_at(base_dir, "HEAD")
        live, files = live_hits(base_dir, data, _pathspecs(base_dir), lambda text: _in_plan(text, plan))
        findings += live
    base = _common.status_diff_base(root)
    if base is None:
        print("  SKIP: the lint and amendment-row legs have no diff base")
    else:
        findings += _amendment_retention.rows_file_messages(rows_rel, _git(base_dir, "show", f"{base}:{rows_rel}"), rows_text)
        if clean:
            lint, scanned = _lint(data, base_dir, base)
            findings += [item for item in lint if item not in findings]
    if findings:
        failed.append(_LABEL)
        for finding in findings:
            print(f"  FAIL: {finding}")
    else:
        print(
            f"  PASS: {_CONTRACT} satisfies every rule, {noted} noted Decisions carry the note, {files} live files "
            f"and {scanned} added governed lines use glossary names."
        )
    registry.examined(items + files + scanned, unit="glossary_items_and_lines")
# timing trial, never merged
