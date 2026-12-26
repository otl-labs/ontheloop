"""validate_environment_reads (rec-6725, rec-6727; Decision 224 cl.5-6): every environment name the repository's Python
reads, and every secret and repository variable its workflows read, is a settings row's variable in
docs/contracts/project-configuration.yaml or a row of docs/contracts/environment-reads.yaml.

Fails closed, naming the file, on a contract, settings file or roadmap it cannot read: YAML that does not parse, a missing
key, a wrong-typed or blank value; in the first two a repeated key; in the contract an unknown key, a key that semantics
does not describe, no tree, or a supplied prefix that is not an upper-case word and an underscore.

Fails on: a name read with no home, or with two; a row that names a variable nothing reads; a deploy_output,
process_handoff or github_gating row whose file is absent, is not spelled as git lists it, is the contract itself or
never names the variable; a vendor_inputs row whose settings row does not export the variable, or whose basis is no
clause of an existing Decision; a pending owner that does not resolve or is a closed or deferred roadmap item; a name the
base's shrinking lists lack; a one_run_override that a file under setter_trees names; a read whose name does not resolve
and whose function has no computed row, or makes another number of such reads than its row covers; a computed row for a
function that makes none, or that lists a name its file never writes; a tree with no file to read; a file that does not
parse or is not UTF-8. A settings row's exports never cover a read (cl.3). An unreachable origin/main
skips only the comparison with the base's lists, and says so.

A secret's home is a secret or private row, a deploy_output or workflow_pending; a repository variable's is
github_gating, deploy_output or workflow_pending, never a row (cl.5). The file named for either is outside .github/, or
the workflow that reads a new secret could stand as its own setter. _environment_read_scan.py and _workflow_name_scan.py
say what a read is and what each does not see.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from scripts.checks import _common, _marker_guard, registry
from scripts.checks.contracts._environment_read_scan import ModuleReads, scan
from scripts.checks.contracts._workflow_name_scan import scan as workflow_scan
from scripts.checks.contracts.release_table import tracked_paths
from scripts.checks.decisions.consolidation import partition
from scripts.decisions.ids import BadDecisionId, parse_decision_id
from scripts.decisions_md import decision_rels, iter_decision_sections
from scripts.paths import contract_rel, role_rel
from scripts.platform_roadmap_state import load as load_roadmap
from scripts.settings.schema import parse_text

CONTRACT_REL = contract_rel("environment-reads.yaml")
_SETTINGS_REL = contract_rel("project-configuration.yaml")
_CHECK_LABEL = "Environment reads"
_DECISION_SECTION = re.compile(r"^\*\*Decision\b[^\n]*?\*\*.*?(?=^\*\*[A-Z][^\n*]*\*\*|\Z)", re.DOTALL | re.MULTILINE)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_Prefix = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]*_$")]


class VendorInput(_Strict):
    row: _Text
    basis: _Text


class Output(_Strict):
    file: _Text
    written_as: _Text


class SettingsRow(BaseModel):
    id: _Text
    kind: _Text
    variable: _Text | None = None
    exports: list[_Text] = []


class Settings(BaseModel):
    settings: Annotated[list[SettingsRow], Field(min_length=1)]


_Envelope = Literal["id", "class", "contract_version", "status", "ratified_via", "description", "subject", "evaluator"]


class Contract(_Strict):
    contract: dict[_Envelope, object]
    amendment_log: list[dict[str, object]]
    semantics: dict[str, _Text]
    trees: Annotated[list[_Text], Field(min_length=1)]
    supplied_prefixes: dict[_Prefix, _Text]
    supplied_fact: dict[str, _Text]
    deploy_output: dict[str, _Text | Output]
    process_handoff: dict[str, _Text]
    vendor_inputs: dict[str, VendorInput]
    pending: dict[str, _Text]
    one_run_override: dict[str, _Text]
    workflow_trees: Annotated[list[_Text], Field(min_length=1)]
    setter_trees: Annotated[list[_Text], Field(min_length=1)]
    github_gating: dict[str, _Text]
    workflow_pending: dict[str, _Text]
    computed: dict[str, Annotated[list[_Text], Field(min_length=1)] | _Text]
    computed_reads: dict[str, Annotated[int, Field(ge=2)]]

    @model_validator(mode="after")
    def _semantics_cover_the_keys(self) -> Self:
        keys = {*type(self).model_fields, "not_seen"} - {"contract", "amendment_log", "semantics"}
        if odd := sorted(keys ^ self.semantics.keys()):
            raise ValueError(f"semantics describes every key and no other: {', '.join(odd)}")
        return self

    def names(self) -> Counter[str]:
        sections = (self.supplied_fact, self.deploy_output, self.process_handoff, self.vendor_inputs, self.pending)
        return Counter(name for section in (*sections, self.one_run_override) for name in section)


def _load[T: BaseModel](root: Path, rel: str, model: type[T]) -> tuple[T | None, list[str]]:
    """The file at rel as model, or the one finding that says why it is not."""
    try:
        document, findings = parse_text((root / rel).read_text(encoding="utf-8"), rel)
        return (None, findings) if findings else (model.model_validate(document), [])
    except (OSError, ValueError) as exc:
        return None, [f"{rel} is not readable: {exc}"]


def _names(text: str, name: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text) is not None


def _texts(root: Path, trees: list[str], suffixes: tuple[str, ...], noun: str) -> tuple[dict[str, str], list[str]]:
    """Each tracked file under trees with its text, and a finding for an empty tree or a file that is not UTF-8."""
    paths = [p for p in tracked_paths(root) if p.startswith(tuple(trees)) and p.endswith(suffixes) and (root / p).is_file()]
    findings = [f"tree {t} holds no {noun}" for t in trees if not any(p.startswith(t) for p in paths)]
    sources = {}
    for p in paths:
        try:
            sources[p] = (root / p).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{p} is not UTF-8, so its reads are unknown")
    return sources, findings


def _reads(contract: Contract, root: Path) -> tuple[dict[str, ModuleReads], list[str]]:
    sources, findings = _texts(root, contract.trees, (".py",), "Python file")
    found, unread = scan(sources)
    return found, findings + unread


def _check_computed(contract: Contract, found: dict[str, ModuleReads]) -> list[str]:
    sites = {f"{rel}::{where}": nodes for rel, reads in found.items() for where, nodes in reads.computed.items()}
    findings = [
        f"{site.partition('::')[0]}:{min(n.lineno for n in nodes)} reads a name the check cannot resolve: add {site} to"
        " computed with the names it reads"
        for site, nodes in sites.items()
        if site not in contract.computed
    ]
    findings += [f"computed row {site} has no such read: remove it" for site in contract.computed if site not in sites]
    findings += [
        f"computed_reads {s} is no computed row: remove it" for s in contract.computed_reads if s not in contract.computed
    ]
    return findings + [
        f"{site} makes {len(sites[site])} reads the check cannot resolve and its row covers {declared}: name what each"
        " reads in computed, then set computed_reads"
        for site in contract.computed
        if site in sites and len(sites[site]) != (declared := contract.computed_reads.get(site, 1))
    ]


def _check_computed_names(contract: Contract, root: Path) -> list[str]:
    """A listed name its file never writes is one the function no longer reads."""
    listed = {site: names for site, names in contract.computed.items() if isinstance(names, list)}
    files = {rel: root / rel for rel in {site.partition("::")[0] for site in listed}}
    texts = {rel: path.read_text(encoding="utf-8", errors="replace") for rel, path in files.items() if path.is_file()}
    return [
        f"computed row {site} lists {name}, which its file never names: remove it"
        for site, names in listed.items()
        for name in names
        if not _names(texts.get(site.partition("::")[0], ""), name)
    ]


def _workflow_reads(contract: Contract, root: Path) -> tuple[dict[tuple[str, str], str], list[str]]:
    sources, findings = _texts(root, contract.workflow_trees, (".yml", ".yaml"), "workflow file")
    read, unread = workflow_scan(sources)
    return read, findings + unread


def _check_workflow_names(contract: Contract, read: dict[tuple[str, str], str], rows: list[SettingsRow]) -> list[str]:
    """A secret is a secret or private row's variable or a class below; a repository variable is never a row's (cl.5)."""
    held = {r.variable for r in rows if r.variable and r.kind in ("secret", "private")}
    homes = {
        "secrets": held | set(contract.deploy_output) | set(contract.workflow_pending),
        "vars": set(contract.deploy_output) | set(contract.github_gating) | set(contract.workflow_pending),
    }
    findings = [
        f"{at} reads {context}.{name}, which has no home: give a secret a row in {_SETTINGS_REL}, or name its class in"
        f" {CONTRACT_REL}"
        for (context, name), at in sorted(read.items())
        if name not in homes[context]
    ]
    for name in sorted({name for _, name in read}):
        by = contract.deploy_output.get(name) or contract.github_gating.get(name)
        rel = by.file if isinstance(by, Output) else by
        if rel and rel.startswith(".github/"):
            findings.append(f"{name}: {rel} reads it, so it cannot be what sets it: name the file that records who does")
    variables = {r.variable for r in rows if r.variable}
    declared = Counter([*contract.github_gating, *contract.workflow_pending, *contract.names(), *sorted(variables)])
    names = {name for _, name in read}
    for name in [*contract.github_gating, *contract.workflow_pending]:
        findings += [f"{name} has more than one home: keep one"] if declared[name] > 1 else []
        findings += [f"{name} is listed and no workflow reads it: remove the row"] if name not in names else []
    return findings


def _under(tree: str, path: str) -> bool:
    return fnmatchcase(path, tree) if "*" in tree else path.startswith(tree)


def _check_overrides(contract: Contract, root: Path) -> list[str]:
    files = [p for p in tracked_paths(root) if (root / p).is_file()]
    held = {t: [p for p in files if _under(t, p)] for t in contract.setter_trees}
    paths = sorted({p for found in held.values() for p in found})
    texts = {p: (root / p).read_text(encoding="utf-8", errors="replace") for p in paths}
    empty = [f"tree {t} holds no file" for t, found in held.items() if not found]
    return empty + [
        f"one_run_override {name}: {rel} names it, so more than one run can carry it: give it a row or a class"
        for name in contract.one_run_override
        for rel, text in texts.items()
        if _names(text, name)
    ]


def _check_names(contract: Contract, read: dict[str, str], variables: set[str], elsewhere: set[str]) -> list[str]:
    declared, prefixes = contract.names(), tuple(contract.supplied_prefixes)
    findings = [
        f"{at} reads {name}, which has no home: give a setting a row in {_SETTINGS_REL}, or name its class in {CONTRACT_REL}"
        for name, at in sorted(read.items())
        if name not in variables and name not in declared and not name.startswith(prefixes)
    ]
    findings += [
        f"{name} has more than one home: keep one"
        for name, n in declared.items()
        if n > 1 or name in variables or name.startswith(prefixes)
    ]
    # only a deploy_output row may be there for a workflow alone
    seen = read.keys() | (elsewhere & contract.deploy_output.keys())
    findings += [f"{name} is listed and nothing reads it: remove the row" for name in declared if name not in seen]
    return findings


def _open_owners(root: Path) -> set[str]:
    """The roadmap items, and their criteria as item:criterion, that are still open."""
    roadmap = load_roadmap(root / role_rel("roadmap"))
    items = [i for i in roadmap.tier_items if i.status in ("not_started", "in_progress")]
    return {i.id for i in items} | {f"{i.id}:{c.id}" for i in items for c in i.exit_criteria if c.status == "open"}


def _clause_exists(root: Path, basis: str) -> bool:
    """basis is an otl clause id and its Decision's own text, not its problem or its options, counts up to that clause."""
    try:
        cited = parse_decision_id(basis)
    except BadDecisionId:
        return False
    texts = [(root / rel).read_text(encoding="utf-8") for rel in decision_rels() if (root / rel).is_file()]
    sections = [section for text in texts for section in iter_decision_sections(text)]
    blocks = [block for heading, block in sections if int(heading.group(1)) == cited.number]
    units = {unit for block in blocks for text in _DECISION_SECTION.findall(block) for unit in partition(cited.number, text)}
    wanted = {f"{cited.number} pt{n}" for n in range(1, (cited.clause or 0) + 1)}
    return cited.issuer == "otl" and bool(wanted) and wanted <= units


def _check_rows(contract: Contract, exports: dict[str, list[str]], root: Path) -> list[str]:
    findings, tracked = [], set(tracked_paths(root))
    named = [*contract.deploy_output.items(), *contract.process_handoff.items(), *contract.github_gating.items()]
    setters = [(name, *((by.file, by.written_as) if isinstance(by, Output) else (by, name))) for name, by in named]
    paths = {rel: root / rel for rel in {rel for _, rel, _ in setters}}
    texts = {rel: path.read_text(encoding="utf-8", errors="replace") for rel, path in paths.items() if path.is_file()}
    for name, rel, written in setters:
        if rel not in texts or not _names(texts[rel], written):
            findings.append(f"{name}: {rel} is absent or never names {written if written != name else 'it'}")
        elif rel not in tracked or rel == CONTRACT_REL:
            findings.append(f"{name}: {rel} proves nothing: name the file that sets it, spelled as git lists it")
    try:
        owners = _open_owners(root)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return [*findings, f"{role_rel('roadmap')} is not readable, so no pending owner can be checked: {exc}"]
    for name, row in contract.vendor_inputs.items():
        if name not in exports.get(row.row, []):
            findings.append(f"vendor_inputs {name}: settings row {row.row} does not export it")
        if not _clause_exists(root, row.basis):
            findings.append(f"vendor_inputs {name}: basis {row.basis} is no clause (otl-N#cN) of an existing Decision")
    return findings + [
        f"pending {name}: owner {owner} is no rec and no open roadmap item or criterion"
        for name, owner in [*contract.pending.items(), *contract.workflow_pending.items()]
        if not re.fullmatch(r"rec-\d+", owner) and owner not in owners
    ]


def _check_pending(contract: Contract, base_reader: Callable[[str], str | None]) -> list[str]:
    base_text = base_reader(CONTRACT_REL)
    if base_text is None:
        if base_reader(_SETTINGS_REL) is None:
            print("  SKIP (pending only shrinks): origin/main unreachable (advisory locally, authoritative in CI).")
        return []
    base, unparsed = parse_text(base_text, f"origin/main's {CONTRACT_REL}")
    if not isinstance(base, dict):
        return unparsed or [f"origin/main's {CONTRACT_REL} is not readable: it is no mapping"]
    pending = base.get("pending") or {}
    # a name may move from pending to one_run_override, never back
    overrides = {**pending, **(base.get("one_run_override") or {})}
    groups = [("pending", contract.pending, pending), ("one_run_override", contract.one_run_override, overrides)]
    if "workflow_pending" in base:
        groups.append(("workflow_pending", contract.workflow_pending, base["workflow_pending"] or {}))
    return [
        f"{key} {name} is new: give it a home, the list only shrinks"
        for key, names, known in groups
        for name in names
        if name not in known
    ]


def findings_for(root: Path, base_reader: Callable[[str], str | None]) -> tuple[list[str], int | None, int]:
    """What the check has to say, how many names it read, and how many computed rows list no name; no count when the
    contract or the settings file cannot be read, since then nothing was judged."""
    contract, unread = _load(root, CONTRACT_REL, Contract)
    settings, unreadable = _load(root, _SETTINGS_REL, Settings)
    if contract is None or settings is None:
        return unread + unreadable, None, 0
    rows = settings.settings
    exports = {r.id: r.exports for r in rows}
    found, findings = _reads(contract, root)
    read = {name: f"{rel}:{line}" for rel, reads in found.items() for name, line in reads.names.items()}
    for site, names in contract.computed.items():
        if isinstance(names, list):
            read = {**dict.fromkeys(names, site), **read}
    in_workflows, hidden = _workflow_reads(contract, root)
    variables, elsewhere = {r.variable for r in rows if r.variable}, {name for _, name in in_workflows}
    findings += _check_computed(contract, found) + _check_names(contract, read, variables, elsewhere)
    findings += hidden + _check_workflow_names(contract, in_workflows, rows) + _check_overrides(contract, root)
    findings += _check_rows(contract, exports, root) + _check_computed_names(contract, root)
    findings += _check_pending(contract, base_reader)
    return findings, len(read.keys() | elsewhere), sum(isinstance(names, str) for names in contract.computed.values())


@registry.register("validate_environment_reads", owner="platform")
def validate_environment_reads(
    failed: list[str], root: Path | None = None, base_reader: Callable[[str], str | None] | None = None
) -> None:
    """Fail if the Python under trees reads an environment name that no settings row and no contract row covers."""
    print(f"\n=== {_CHECK_LABEL} ({CONTRACT_REL}) ===")
    base = root if root is not None else _common.ROOT
    findings, count, unlisted = findings_for(base, base_reader or _marker_guard.default_base_reader)
    if findings:
        failed.append(_CHECK_LABEL)
    for finding in findings:
        print(f"  FAIL: {finding}")
    if not findings:
        print(f"  PASS: all {count} environment names have one home; {unlisted} computed rows list no name.")
    if count is None:
        registry.skipped("the contract or the settings file is not loadable")
    else:
        registry.examined(count, unit="environment_names")
