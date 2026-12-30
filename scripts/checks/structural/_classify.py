"""Structural-size classification + measurement engine (SGE-01/SGE-02/SGE-04, Decision 166).

Shared by validate_structural_size_limits and validate_structural_size_budget_raises so
their scan roots can never drift apart (the scripts/checks/sloc/_shared.py::
iter_gated_py_files precedent). Layered first-match-wins classification: exclusions, then
the provenance override (generated_pinned membership or a narrow do-not-edit banner in the
first 10 lines), then the ordered classes:[] directory+extension globs, then the mandatory
residual default. Field semantics for the class table, the counting rule, the glob grammar
and the long-line threshold live in config/structural_size_classes.yaml (Decision 86/127
routing), not here.

Imports ROOT from scripts.checks._common and never recomputes it
(tests/test_checks_registry.py::TestNoLocalRootRecomputation enforces this repo-wide).
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Iterator

import yaml

from scripts.checks import _common
from scripts.paths import CONTRACTS_REL, role, role_rel

# Narrow provenance banner: a self-description of authorship ("generated") is not a
# machine-ownership claim (audit Q8 seed 1) -- a loose regex matched
# audits/size-governance-expansion-3dee4a5.yaml and docs/plans/PLAN-dcg-decisions-index.yaml
# on the bare word "generated" in prose. This pattern requires the exact
# "GENERATED -- DO NOT EDIT" phrase and is scanned only over the file's first 10 lines.
_BANNER_RE = re.compile(r"GENERATED\s*--\s*DO NOT EDIT")
_BANNER_SCAN_LINES = 10

_registry_cache: dict[str, dict] = {}


# This repository's own part of the registry, in the structural_size_budgets role's file; every other key belongs to
# the shipped class table, the structural_size_classes role's file.
_ROSTER_KEYS = frozenset(
    {
        "generated_pinned",
        "contract_rows",
        "defer_to_incumbent",
        "budgets",
        "budget_notes",
        "long_line_budgets",
        "byte_budgets",
    }
)
_CONTRACTS_SLUG = "contracts"


def compose(classes: Any, rosters: Any) -> dict:
    """The one registry both files make, each `defer_to_incumbent` entry folded into the class row it names. A key in
    the wrong file raises: a roster beside the class table would be read by no raise guard, and a class row among the
    rosters would shadow the shipped one. So does a deferral for a class the table does not have, or a file or a
    `defer_to_incumbent` value that is no mapping."""
    if not (isinstance(classes, dict) and isinstance(rosters, dict)):
        raise ValueError("structural-size registry: the class table and the rosters must each be a mapping")
    rows = classes.get("classes") or []
    deferrals = rosters.get("defer_to_incumbent")
    deferrals = {} if deferrals is None else deferrals
    if not isinstance(deferrals, dict):
        raise ValueError("structural-size registry: defer_to_incumbent must map a class slug to its files")
    misplaced = (classes.keys() & _ROSTER_KEYS) | (rosters.keys() - _ROSTER_KEYS - {"schema_version"})
    misplaced |= {"defer_to_incumbent" for row in rows if "defer_to_incumbent" in row}
    if misplaced:
        raise ValueError(f"structural-size registry: {sorted(misplaced)} sit in the wrong file (class table or rosters)")
    unknown = sorted(set(deferrals) - {row["slug"] for row in rows})
    if unknown:
        raise ValueError(f"structural-size registry: defer_to_incumbent names no class in the table: {unknown}")
    folded = [{**row, "defer_to_incumbent": deferrals[row["slug"]]} if row["slug"] in deferrals else row for row in rows]
    own = {key: value for key, value in rosters.items() if key != "defer_to_incumbent"}
    return {**own, **classes, "classes": folded}


def class_table_path() -> Path:
    """The shipped class table, read from the release and never from the project it measures."""
    return role("structural_size_classes")


def _read_yaml(path: Path) -> Any:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {} if data is None else data


def load_registry() -> dict:
    """The composed registry (the class table plus this repository's rosters), memoized per
    _common.ROOT value (mirrors scripts.checks._marker_guard.load_decision_bodies's
    per-ROOT cache -- a patched ROOT in a test gets its own fresh parse)."""
    root_key = str(_common.ROOT)
    cached = _registry_cache.get(root_key)
    if cached is not None:
        return cached

    data = compose(_read_yaml(class_table_path()), _read_yaml(_common.ROOT / role_rel("structural_size_budgets")))
    _registry_cache[root_key] = data
    return data


def effective_lines(text: str) -> int:
    """PINNED counting rule: non-blank lines whose first non-whitespace character is not
    '#'. Applied verbatim to every class, no per-language comment handling."""
    return len([ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")])


def longest_line(text: str) -> int:
    """Character count of the longest raw line (the long-line companion's own unit)."""
    lines = text.splitlines()
    return max((len(ln) for ln in lines), default=0)


def _is_excluded(rel: str, exclusions: dict) -> bool:
    suffixes = tuple(exclusions.get("suffixes") or ())
    if rel.endswith(suffixes):
        return True
    dirs = set(exclusions.get("dirs") or ())
    parts = rel.split("/")
    return any(part in dirs for part in parts[:-1])


def _has_banner(text: str) -> bool:
    head = "\n".join(text.splitlines()[:_BANNER_SCAN_LINES])
    return bool(_BANNER_RE.search(head))


def _read_text(rel: str) -> str:
    full_path = _common.ROOT / rel
    if not full_path.exists():
        return ""
    return full_path.read_text(encoding="utf-8", errors="replace")


def classify_path(rel: str, text: str | None = None) -> str:
    """Layered first-match-wins classification of one repo-relative path.

    `text` is read from disk when omitted (needed only for the provenance banner test --
    generated_pinned membership and every glob-based class need no file read at all, so a
    hypothetical, not-yet-existing path classifies correctly too). Returns "excluded" for
    a suffix/vendored-dir exclusion, "generated" for the provenance override, one of the
    ten remaining named class slugs on a glob match, or "residual" as the mandatory
    terminal default.
    """
    reg = load_registry()
    exclusions = reg.get("exclusions") or {}
    if _is_excluded(rel, exclusions):
        return "excluded"

    if rel in _rows_files(reg):
        return _CONTRACTS_SLUG

    generated_pinned = reg.get("generated_pinned") or []
    if rel in generated_pinned:
        return "generated"

    probe_text = text if text is not None else _read_text(rel)
    if _has_banner(probe_text):
        return "generated"

    for row in reg.get("classes") or []:
        slug = row["slug"]
        if slug in ("generated", "residual"):
            continue
        for pattern in row.get("include") or []:
            if fnmatch.fnmatch(rel, pattern):
                return slug

    return "residual"


def _rows_files(reg: dict) -> dict:
    """The contract_rows roster, or an empty one when its value is no mapping (rows_file_violations reports that)."""
    entries = reg.get("contract_rows")
    return entries if isinstance(entries, dict) else {}


def _names(root: Path, contract: str, rel: str) -> bool:
    """Whether `contract` is a contract whose text holds `rel` itself, not only a longer path that contains it."""
    owner = root / contract
    if not (contract.startswith(f"{CONTRACTS_REL}/") and owner.is_file()):
        return False
    return bool(re.search(rf"(?<![\w./-]){re.escape(rel)}(?![\w/-]|\.\w)", owner.read_text(encoding="utf-8")))


def rows_file_violations(reg: dict, root: Path) -> list[str]:
    """E5: a `contract_rows` entry maps one data file outside docs/contracts/ to the contract that names it, one file per
    contract. The file is measured as that class, and no roster raises it: `byte_budgets` keys can only name contracts."""
    entries = _rows_files(reg)
    if "contract_rows" in reg and not isinstance(reg["contract_rows"], dict):
        return [f"E5: contract_rows must be a mapping of rows file -> contract, got {type(reg['contract_rows']).__name__}."]
    violations: list[str] = []
    taken: dict[str, str] = {}
    deferrals = [row.get("defer_to_incumbent") for row in reg.get("classes") or []]
    deferred = {path for entry in deferrals if isinstance(entry, dict) for path in entry}
    for rel, contract in sorted(entries.items(), key=lambda entry: str(entry[0])):
        label = f"E5: contract_rows `{rel}`"
        if not (isinstance(rel, str) and isinstance(contract, str)):
            violations.append(f"{label}: `{contract}` -- an entry is a rows file's path and its contract's path, both text.")
            continue
        try:
            data_file = not rel.startswith(f"{CONTRACTS_REL}/") and (root / rel).is_file()
            named = _names(root, contract, rel)
        except (OSError, UnicodeDecodeError) as exc:
            violations.append(f"{label}: `{contract}` -- one of the two cannot be read ({type(exc).__name__}).")
            continue
        if not data_file:
            violations.append(f"{label} names no data file outside {CONTRACTS_REL}/.")
        if _is_excluded(rel, reg.get("exclusions") or {}):
            violations.append(f"{label} is a file the exclusions skip -- it would go unmeasured.")
        if not named:
            violations.append(f"{label}: `{contract}` is no contract that names this file.")
        if contract in taken:
            violations.append(f"{label}: `{contract}` already has the rows file `{taken[contract]}`; one table has one.")
        taken.setdefault(contract, rel)
        for roster in ("budgets", "long_line_budgets"):
            if rel in (reg.get(roster) or {}):
                violations.append(f"{label} also sits in `{roster}` -- a rows file keeps the limits of the contracts class.")
        if rel in deferred:
            violations.append(f"{label} also sits in `defer_to_incumbent` -- that would leave the file unmeasured.")
    return violations


def iter_measured_files() -> Iterator[tuple[str, str]]:
    """Yield (rel, slug) for every tracked, non-excluded, GOVERNED file over `git
    ls-files` -- excluding exempt classes (generated, workflow_outputs, test_fixtures) and
    every path in the roadmaps row's defer_to_incumbent list (docs/ROADMAP-PLATFORM.yaml,
    deferred to its incumbent validate_platform_roadmap gate per Decisions 114/147).
    """
    reg = load_registry()
    classes_by_slug = {row["slug"]: row for row in reg.get("classes") or []}
    roadmaps_row = classes_by_slug.get("roadmaps") or {}
    defer_to_incumbent = set(roadmaps_row.get("defer_to_incumbent") or [])

    result = _common.run(["git", "ls-files"], capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT)
    tracked = result.stdout.splitlines() if result.returncode == 0 else []

    for rel in sorted(tracked):
        if rel in defer_to_incumbent:
            continue
        text = _read_text(rel)
        if not text and not (_common.ROOT / rel).exists():
            continue
        slug = classify_path(rel, text=text)
        if slug == "excluded":
            continue
        class_row = classes_by_slug.get(slug)
        if class_row is None or not class_row.get("governed", False):
            continue
        yield rel, slug
