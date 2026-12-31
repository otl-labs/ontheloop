"""The shipped form of a contract (rec-6738): its text without what is this repository's own.

shipped_contract(name) is what a build calls: it refuses a contract whose release-classification row is not
release_schema_defaults (a split row still holds this repository's own content), and one whose shipped form still names
something of this repository's (own_names). unshippable() asks the same of every contract with that row, for the
release-classification check. shipped_form(name, text) is the change itself, text in and text out: HISTORY lists become
empty lists, so the strict models that require the key still load the file, OWN_VALUES and OWN_PARTS are taken out or
replaced, and On The Loop's decisions are cited by otl id (otl-294#c4), since an adopter's own are dec ids; SAMPLES stay as
written. A shipped form is build output: never write one into the tree, where the lost-row guard reads the history.

own_names reads the path or file name of a contract as well, and finds each that does not ship. It does not judge other paths
outside bin/ and the declared source and test roots: those are cross-references, not code an
adopter would run. Before such a path, ./ or one shell expansion ($ROOT/) stands for the project root; any other folder makes
it a path elsewhere, which is not read. A path with a wildcard or a placeholder is judged by the folder before the first one,
and one with `*` also by each file row it matches and each folder row it reaches: all of them have to ship.

A path is dotted keys from the top of the file; `*` is every value of a mapping or a list.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import yaml

from scripts import contract_rules
from scripts.checks import registry
from scripts.checks._source_roots import SourceRootsError, require_source_roots
from scripts.checks._testpaths import TestRootsError, require_test_roots
from scripts.checks.contracts import release_table
from scripts.decisions.citations import by_otl_id, unread_citations
from scripts.decisions.ids import GRAMMAR_CONTRACT, load_id_grammar
from scripts.paths import CONTRACTS_REL, ProjectPaths, contract, contract_rel, current

HISTORY = ("amendment_log", "previous_versions", "fields.*.amendment_log")
# Blocks that hold this repository's own values, per contract. A path stays after its block has moved out, so that the
# block cannot come back unseen.
OWN_BLOCKS: dict[str, tuple[str, ...]] = {
    "check-accounting.yaml": ("decision_181_residuals",),
    "contract-population.yaml": (
        "ratchet.grandfathered_max",
        "ratchet.status_active_max",
        "ratchet.raisability_asymmetry",
        "amendment_log_retention.exempt_files",
        "amendment_log_retention.exempt_files_reason",
    ),
    "data-modeling-standard.yaml": ("arrival_expectations.tables",),
    "decision-entry.yaml": ("field_grammar.projection_residue",),
    "executor-personas.yaml": (
        "fixture_kind.personas",
        "apply_verdict_personas",
        "personas.*.implementation.owning_item",
        "capability_vocabulary.capabilities.*.binding.*.owning_item",
    ),
    "inference-provider.yaml": (
        "note",
        "plan_compliance_checklist",
        "tier_model.tiers.*.billing_shape",
        "tier_model.tiers.*.cold_start_assertion",
        "model_id_formats.litellm_tier_models",
        "model_id_formats.litellm_persona_selection.personas",
        "model_id_formats.litellm_persona_selection.first_role",
    ),
    "plan-obligations.yaml": ("frozen_companions", "registration_surfaces"),
    "ports.yaml": (
        "coupling_findings",
        "ports.*.conformance_suite",
        "ports.*.adapters.*.status",
        "ports.*.adapters.*.location",
        "ports.*.adapters.*.owning_item",
        "ports.*.oracle.status",
        "ports.*.oracle.owning_item",
    ),
    "project-configuration.yaml": ("settings.*.this_repository",),
}
# What a contract says about this repository alone: when and how it was settled here, what generated it, and who may call
# it here (principal_classes). None takes the key out, a string replaces the value where the contract model requires one.
OWN_VALUES: dict[str, str | None] = {
    "contract.ratified_at": None,
    "contract.ratified_via": "the upstream repository",
    "contract.provisional_v0": None,
    "contract.governance.principal_classes": None,
    "contract.projects_to.generator": None,
    "contract.projects_to.note": None,
    "ratified_at": None,
    "ratified_via": None,
    "landed_by": None,
    "last_updated": None,
    "decisions_cited": None,
}
# Parts of one contract that say something of this repository alone: None takes the part out, any other value stands in its
# place. The source keeps them. This is an exception to otl-301#c1 (a file holding two kinds splits); an entry goes when its
# part moves out of the contract or starts to ship.
OWN_PARTS: dict[str, dict[str, Any]] = {
    "implement-scope-boundary.yaml": {
        "invariants.content.earned_autonomy": None,
        "invariants.content.enforcement_coverage.*.residual_owner": "the upstream repository",
        "sanction_rows.roadmap_liveness_baseline_shrink": None,
        "unmodelled_companions": [],
    },
}
# validate_glossary reads the Decision that ratified the glossary out of this value, so that Decision alone ships.
KEPT = frozenset({("glossary.yaml", "contract.ratified_via")})
# Where a contract shows a citation or an id as data: the text named here, or the whole value for None, ships as written.
SAMPLES: dict[str, dict[str, str | None]] = {
    "decision-entry.yaml": {
        "field_grammar.*.accepted_forms.*.example": None,
        "field_grammar.*.rejected_forms.*.example": None,
    },
    "ops_decisions.yaml": {
        "fields.id.description": "(e.g. dec-084)",
        "fields.related_decisions_v2.description": '["dec-083", "dec-044"]',
    },
}
# The glossary defines the words "this repository" and says that shipped text does not use them: a mention, not a use.
MENTIONED = frozenset(
    ("glossary.yaml", path, "this repository")
    for path in ("terms.this_repository.written", "terms.this_repository.do_not_use_for", "anti_patterns.2")
)
# The release classification's list of pointers to a contract that does not ship, in wording only an approval can change. One
# that is no longer there is refused, so the list only shrinks.
PENDING = "pending_pointers"
_POINTER_KEYS = ("contract", "at", "target")
# What reads as the adopter's own, or as nothing, in an adopter's repository. A Decision is not here: it has an otl form.
_OWN_NAMES = (
    ("a recommendation", re.compile(r"\brec-\d+\b")),
    ("a plan", re.compile(r"\bPLAN-[a-z0-9][a-z0-9-]*")),
    ("a roadmap item", re.compile(r"\bT-?\d+\.\d+[a-z]?\b")),
    ("a candidate decision", re.compile(r"\bCD\.\d+\b")),
    ("a work label", re.compile(r"\b(?:slice|plan)s? \d[\w-]*", re.IGNORECASE)),
    ("this repository", re.compile(r"\bthis repo(?:sitory)?\b", re.IGNORECASE)),
)
# The label is slice(s) or plan(s), one space and a digit, in any case: a number in words, slice-2 and floorplan 3 pass.
# A rule says what holds, so a date in one is when this repository measured or changed something. Elsewhere a date can be data.
# _DATE ends on (?!\d), not \b: a time may follow the day directly (2026-10-09T11:00:00Z).
_RULES, _DATE = "audit_invariants.", re.compile(r"\b20\d\d-\d\d-\d\d(?!\d)")
_WORD = re.compile(r"(?<![\w./-])\w+")
# A path may hold wildcards and placeholders, but not end on one of ./- or be nothing else: tests/** is the bare folder.
_OPEN = r"\*|\{[\w,]*\}|<[\w-]+>"
_PATH_REST = rf"(?:[./-]|{_OPEN})*\w(?:[\w./-]|{_OPEN})*(?<![./-])"
# What stands for the project root before a path: ./, or one shell expansion. A named folder there is another folder.
_AT_ROOT = re.compile(r"(?<![\w./-])(?:\.|\$\w+|\$\{[^{}]*\}|\$\([^()]*\))/$")
_CONTRACT_FILE = re.compile(rf"(?<![\w.$-])({re.escape(CONTRACTS_REL)}/)?((?:[\w-]+/)*[\w-]+\.(?:yaml|txt))(?![\w-])(?!\.\w)")
_HISTORY_KEYS = frozenset(spec.rsplit(".", 1)[-1] for spec in HISTORY)
_SHIPS = "release_schema_defaults"
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class NotShippable(ValueError):
    """The contract has no shipped form as it stands."""


def _plain(node: Any, depth: int = 0) -> bool:
    """Whether the walks below can follow the value: no set, no pair list, nothing nested past 50."""
    if isinstance(node, set | tuple) or depth > 50:
        return False
    items = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
    return all(_plain(value, depth + 1) for value in items)


def _parse(name: str, text: str) -> dict[str, Any]:
    try:
        aliased = any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(text, Loader=_LOADER))
        data = None if aliased else contract_rules.parse_yaml(text)
    except (yaml.YAMLError, ValueError) as exc:  # YAML reads 2026-13-45 as a date, and that is a plain ValueError
        raise NotShippable(f"{name}: {exc}") from exc
    except Exception as exc:  # a tag such as !!bool or !!int raises whatever its constructor trips on
        raise NotShippable(f"{name}: cannot be read as YAML ({exc!r})") from exc
    if aliased:  # each walk below, and the shipped form itself, would hold every copy: a short chain never ends
        raise NotShippable(f"{name}: repeats a value by a YAML alias; write the value out where it is used")
    if not _plain(data):
        raise NotShippable(f"{name}: holds a set, a pair list or a value nested past 50")
    if not isinstance(data, dict) or not isinstance(data.get("contract"), dict):
        raise NotShippable(f"{name}: no contract header, so not a contract")
    return data


def _sites(node: Any, parts: tuple[str, ...], at: str = "") -> Iterator[tuple[Any, Any, str]]:
    """(holder, key, path) of every value a path names; `*` is each value of a mapping or a list."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in list(items):
        if parts[0] not in ("*", key):
            continue
        path = f"{at}.{key}" if at else str(key)
        if len(parts) == 1:
            yield node, key, path
        else:
            yield from _sites(value, parts[1:], path)


def _stray_history(node: Any, at: str = "") -> Iterator[str]:
    """Where a list or a mapping stands under a history key. A plain string there is content."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        path = f"{at}.{key}" if at else str(key)
        if key in _HISTORY_KEYS and isinstance(value, dict | list) and value:
            yield path
        else:
            yield from _stray_history(value, path)


def _strings(node: Any, at: str = "") -> Iterator[tuple[str, str]]:
    """(path, text) of every key and every value that is a string, or a date, which YAML reads from bare text."""
    if isinstance(node, str | dt.date):
        yield at, str(node)
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        path = f"{at}.{key}" if at else str(key)
        if isinstance(key, str | dt.date):
            yield path, str(key)
        yield from _strings(value, path)


def _deployed(active: ProjectPaths) -> re.Pattern[str]:
    """Any name of the frozen identifier families, the one list of what this deployment's resources are called."""
    try:
        listed = contract_rules.parse_yaml(contract("public-identity.yaml", active).read_text(encoding="utf-8"))
        names = [n for row in listed["frozen_identifiers"]["families"] for n in row["family"].split(", ")]
    except Exception as exc:  # the file, its YAML and its shape each fail in their own way
        raise NotShippable(f"public-identity.yaml: frozen_identifiers.families cannot be read ({exc!r})") from exc
    if not names or not all(
        re.search(r"[^\W_]", name) for name in names
    ):  # a name without a letter or digit would match everywhere
        raise NotShippable("public-identity.yaml: frozen_identifiers.families holds no name, or an empty one")
    return re.compile("|".join(map(_family, names)))


def _family(name: str) -> str:
    """The pattern of one frozen name. A path's own slash is where it starts, also in an ARN (parameter/agent-platform/x).
    Any other name starts a word, and an exact one may go on as a longer name (agent_platform_admin), not as another word
    (agent_platforms)."""
    stem = re.escape(name.rstrip("*"))
    start = "" if name.startswith("/") else r"(?<!\w)(?<!\w-)"
    return start + stem + (r"[\w/-]*" if name.endswith(("*", "/")) else r"(?:[A-Z\d_-][\w-]*)?(?![\w-])")


def _code_ships(name: str, table: release_table.Table) -> bool:
    """Whether a path or a dotted name (a package, a module or an attribute of one) is classified as shipping."""
    name = re.sub(r"(?<=/)(?:\.?/)+", "", name)  # a//b and a/./b name what a/b does
    if opened := re.search(_OPEN, name):
        # A wildcard names files that exist, so each row it reaches counts too; a placeholder is a name still to choose.
        rows = [table.resolve(name[: opened.start()].rstrip("./-") + "/")]
        if "*" in name:
            file, folder = _wildcard(name), _reached(name, opened.start())
            rows += [row for path, row in table.files.items() if file.fullmatch(path)]
            rows += [row for path, row in table.directories.items() if folder.fullmatch(path)]
        return all(map(_is_shipping, rows))
    parts = name.split(".")
    stems = [name] if "/" in name else ["/".join(parts[:n]) for n in range(len(parts), 1, -1)]
    path = name if "/" in name else f"{stems[0]}.py"
    for stem in stems:
        if f"{stem}.py" in table.files or f"{stem}/" in table.directories:
            path = f"{stem}.py" if f"{stem}.py" in table.files else f"{stem}/__init__.py"
            break
    return _is_shipping(table.resolve(path))


def _is_shipping(row: release_table.Row | None) -> bool:
    """Whether code under the row reaches an adopter, in any bucket that does. _ships asks for a contract's one bucket."""
    return row is not None and row.kind == "bucket" and row.bucket != "repository_only"


def _wildcard(name: str) -> re.Pattern[str]:
    """`*` and a placeholder stay inside one folder; `**` does not, and `**/` may be no folder at all."""
    crossing = {"**/": "(?:.*/)?", "**": ".*"}
    parts = re.split(rf"(\*\*/?|{_OPEN})", name)
    return re.compile("".join(crossing.get(p, "[^/]*") if n % 2 else re.escape(p) for n, p in enumerate(parts)))


def _reached(name: str, wildcard: int) -> re.Pattern[str]:
    """The folders a wildcard path goes through: the path cut after each slash and each `**` from its first wildcard on, and
    the whole path, since its last part can be a folder's name."""
    ends = [m.end() for m in re.finditer(r"\*\*|/", name) if m.end() > wildcard]
    return re.compile("|".join(_wildcard(path).pattern for path in (*(name[:end] for end in ends), f"{name}/")))


def _own_check(name: str, table: release_table.Table) -> bool:
    """Whether a bare word is the name of a registered check whose module does not ship."""
    entry = registry._ALL_ENTRIES.get(name)
    return entry is not None and not _code_ships(entry.module, table)


def _code_pattern(project_root: Path) -> re.Pattern[str]:
    """A path or dotted name of repository code: the declared source and test roots, beside the wrappers."""
    try:
        roots = [*(r.directory for r in require_source_roots(project_root)), *require_test_roots(project_root)]
    except (SourceRootsError, TestRootsError) as exc:
        raise NotShippable(f"code names cannot be judged: {exc}") from exc
    paths = "|".join(map(re.escape, ("bin", *roots)))
    dotted = "|".join(re.escape(d) for d in roots if "/" not in d) or "(?!)"  # an empty pattern would match .gitignore
    return re.compile(rf"(?<![\w.-])(?:(?:{paths})/{_PATH_REST}|(?:{dotted})(?:\.[a-z_]\w*)+)")


def _at_root(value: str, pattern: re.Pattern[str]) -> list[re.Match[str]]:
    """What a pattern finds in a value, each standing alone or straight after the project root."""
    found = [(m, value[: m.start()]) for m in pattern.finditer(value)]
    return [m for m, before in found if not before.endswith("/") or _AT_ROOT.search(before)]


def _contract_names(value: str, table: release_table.Table, active: ProjectPaths) -> list[str]:
    """The contracts a value names by file, under docs/contracts/ or alone, that do not ship. A split one ships in part."""
    out = []
    for folder, name in (m.groups() for m in _at_root(value, _CONTRACT_FILE)):
        row = table.resolve(f"{CONTRACTS_REL}/{name}")
        is_contract = folder or (active.project_root / CONTRACTS_REL / name).is_file()
        if is_contract and not (_is_shipping(row) or row is not None and row.kind == "split"):
            out.append(name)
    return out


def _pending(name: str, table: release_table.Table) -> set[tuple[str, str]]:
    """The contract's pending pointers as (path, target). A table without the list excuses nothing."""
    listed = table.data.get(PENDING, [])
    if not isinstance(listed, list) or not all(
        isinstance(entry, dict) and set(entry) == set(_POINTER_KEYS) and all(isinstance(v, str) for v in entry.values())
        for entry in listed
    ):
        raise NotShippable(f"{release_table.CONTRACT_REL}: {PENDING} must be a list of {{{', '.join(_POINTER_KEYS)}}}")
    return {(entry["at"], entry["target"]) for entry in listed if entry["contract"] == name}


def own_names(text: str, table: release_table.Table, paths: ProjectPaths | None = None, *, name: str = "") -> list[str]:
    """Each place a shipped form still names something only this repository has, code that does not ship included, and
    each date in a rule (audit_invariants). A date is found as 2026-10-09, not as 2026-10-9 or 2026/10/09. name is the
    contract's, for MENTIONED."""
    active = paths if paths is not None else current()
    names = (*_OWN_NAMES, ("a deployed resource", _deployed(active)))
    code = _code_pattern(active.project_root)
    out = []
    pending = _pending(name, table)
    for path, raw in _strings(yaml.safe_load(text)):
        value = " ".join(raw.split())
        asked = [(what, pattern) for what, pattern in names if (name, path, what) not in MENTIONED]
        asked += [("a date", _DATE)] if path.startswith(_RULES) else []
        out += [f"{path} names {what} ({hit})" for what, pattern in asked for hit in pattern.findall(value)]
        named = [m.group() for m in _at_root(value, code)]
        out += [f"{path} names code that does not ship ({n})" for n in named if not _code_ships(n, table)]
        targets = _contract_names(value, table, active)
        out += [f"{path} names a contract that does not ship ({n})" for n in targets if (path, n) not in pending]
        pending -= {(path, n) for n in targets}
        out += [f"{path} names a check that does not ship ({n})" for n in _WORD.findall(value) if _own_check(n, table)]
    return out + [f"{at} is in {PENDING} and names no such contract any more ({target})" for at, target in sorted(pending)]


def _cited(name: str, text: str, at: str, ids: re.Pattern[str], sample: str | None = None) -> str:
    """The text with On The Loop's decisions cited by otl id, but for the sample it holds."""
    parts = [by_otl_id(part, grammar=ids) for part in (text.split(sample) if sample else [text])]
    if left := [hit for part in parts for hit in unread_citations(part)]:
        raise NotShippable(f"{name}: {at} cites a decision in a form with no otl id ({left[0]})")
    return (sample or "").join(parts)


def _otl_cited(name: str, node: Any, ids: re.Pattern[str], samples: dict[str, str | None], at: str = "") -> Any:
    if isinstance(node, str):
        return node if at in samples and samples[at] is None else _cited(name, node, at, ids, samples.get(at))
    if isinstance(node, list):
        return [_otl_cited(name, value, ids, samples, f"{at}.{n}") for n, value in enumerate(node)]
    if not isinstance(node, dict):
        return node
    paths = {key: f"{at}.{key}" if at else str(key) for key in node}
    return {
        _cited(name, key, paths[key], ids) if isinstance(key, str) else key: _otl_cited(name, value, ids, samples, paths[key])
        for key, value in node.items()
    }


def shipped_form(name: str, text: str) -> str:
    """The contract's text as an adopter gets it. Raises NotShippable, naming the file at fault, when there is none."""
    data = _parse(name, text)
    own = [path for spec in OWN_BLOCKS.get(name, ()) for _h, _k, path in _sites(data, tuple(spec.split(".")))]
    if own:
        raise NotShippable(f"{name}: holds this repository's own block at {own[0]} ({len(own)} in all)")
    for spec in HISTORY:
        for holder, key, path in _sites(data, tuple(spec.split("."))):
            if not isinstance(holder[key], list):
                raise NotShippable(f"{name}: {path} is not a list")
            holder[key] = []
    for spec, value in OWN_VALUES.items():
        for holder, key, _path in _sites(data, tuple(spec.split("."))):
            if (name, spec) in KEPT:
                holder[key] = str(holder[key]).partition(" / ")[0]
            elif value is None:
                del holder[key]
            else:
                holder[key] = value
    for spec, part in OWN_PARTS.get(name, {}).items():
        for holder, key, _path in _sites(data, tuple(spec.split("."))):
            if part is None:
                del holder[key]
            else:
                holder[key] = part
    for path in _stray_history(data):
        raise NotShippable(f"{name}: change history at {path}, which HISTORY does not name")
    samples = {
        path: kept for spec, kept in SAMPLES.get(name, {}).items() for _h, _k, path in _sites(data, tuple(spec.split(".")))
    }
    try:
        ids = load_id_grammar()
    except Exception as exc:  # the loader raises IdGrammarError, but a bad date or tag gets past it
        raise NotShippable(f"{GRAMMAR_CONTRACT}: id_grammar cannot be used ({exc})") from exc
    data = _otl_cited(name, data, ids, samples)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def _ships(row: release_table.Row | None) -> bool:
    return row is not None and row.kind == "bucket" and row.bucket == _SHIPS


def _shipped(name: str, active: ProjectPaths, table: release_table.Table) -> str:
    row = table.resolve(contract_rel(name))
    if not _ships(row):
        raise NotShippable(release_table.describe(contract_rel(name), row) + ": only a release_schema_defaults contract ships")
    try:
        form = shipped_form(name, contract(name, active).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise NotShippable(f"{name}: {exc}") from exc
    named = own_names(form, table, active, name=name)
    if named:
        raise NotShippable(f"{name}: " + "; ".join(named))
    return form


def shipped_contract(name: str, paths: ProjectPaths | None = None) -> str:
    """Read with contract(), not contract_schema(): a build ships the tree it builds, not the installed package's copy."""
    active = paths if paths is not None else current()
    return _shipped(name, active, release_table.load(active.project_root / release_table.CONTRACT_REL))


def unshippable(table: release_table.Table, listed: Iterable[str], paths: ProjectPaths | None = None) -> list[str]:
    """Why each contract classified as shipping cannot. Persona templates are copied as they stand, so they are not asked."""
    active = paths if paths is not None else current()
    out = []
    for path in listed:
        folder, _, name = path.rpartition("/")
        if folder == CONTRACTS_REL and name.endswith(".yaml") and _ships(table.resolve(path)):
            try:
                _shipped(name, active, table)
            except NotShippable as exc:
                out.append(str(exc))
    return out
