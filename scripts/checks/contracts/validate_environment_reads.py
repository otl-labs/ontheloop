"""validate_environment_reads (rec-6725, rec-6727; Decision 224 cl.5-6): every environment name the repository's Python
reads, and every secret and repository variable its workflows read, is a settings row's variable in
docs/contracts/project-configuration.yaml or a row of docs/contracts/environment-reads.yaml.

Fails closed on a contract or settings file it cannot read: YAML that does not parse, a repeated, unknown or missing
key, a wrong-typed or blank value, no tree, a supplied prefix that is not an upper-case word and an underscore.

Fails on: a name read with no home, or with two; a row that names a variable nothing reads; a deploy_output,
process_handoff or github_gating row whose file is absent, is not spelled as git lists it, is the contract itself or
never names the variable; a vendor_inputs row whose settings row does not export the variable, or whose basis is no
clause of an existing Decision; a pending owner that does not resolve or is a closed roadmap item; a name the base's
shrinking lists lack; a one_run_override that a file under setter_trees names; a read whose name does not resolve and
whose function has no computed row, or a computed row for a function that makes none; a tree with no file to read; a
file that does not parse or is not UTF-8. A settings row's exports never cover a read (cl.3). An unreachable origin/main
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
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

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


class Contract(_Strict):
    contract: dict[str, object]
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

    def names(self) -> Counter[str]:
        sections = (self.supplied_fact, self.deploy_output, self.process_handoff, self.vendor_inputs, self.pending)
        return Counter(name for section in (*sections, self.one_run_override) for name in section)


def _settings(root: Path) -> list[dict[str, Any]]:
    return yaml.safe_load((root / _SETTINGS_REL).read_text(encoding="utf-8"))["settings"]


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
    sites = {f"{rel}::{where}": f"{rel}:{line}" for rel, reads in found.items() for where, line in reads.computed.items()}
    findings = [
        f"{at} reads a name the check cannot resolve: add {site} to computed with the names it reads"
        for site, at in sites.items()
        if site not in contract.computed
    ]
    return findings + [f"computed row {site} has no such read: remove it" for site in contract.computed if site not in sites]


def _workflow_reads(contract: Contract, root: Path) -> tuple[dict[tuple[str, str], str], list[str]]:
    sources, findings = _texts(root, contract.workflow_trees, (".yml", ".yaml"), "workflow file")
    read, unread = workflow_scan(sources)
    return read, findings + unread


def _check_workflow_names(contract: Contract, read: dict[tuple[str, str], str], rows: list[dict[str, Any]]) -> list[str]:
    """A secret is a secret or private row's variable or a class below; a repository variable is never a row's (cl.5)."""
    held = {r["variable"] for r in rows if r.get("variable") and r["kind"] in ("secret", "private")}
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
    variables = {r["variable"] for r in rows if r.get("variable")}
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
        if re.search(rf"\b{name}\b", text)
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
    items = [i for i in load_roadmap(root / role_rel("roadmap")).tier_items if i.status not in ("complete", "reserved")]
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
    for name, by in [*contract.deploy_output.items(), *contract.process_handoff.items(), *contract.github_gating.items()]:
        rel, written = (by.file, by.written_as) if isinstance(by, Output) else (by, name)
        path = root / rel
        whole = rf"(?<![A-Za-z0-9_]){re.escape(written)}(?![A-Za-z0-9_])"
        if not path.is_file() or not re.search(whole, path.read_text(encoding="utf-8", errors="replace")):
            findings.append(f"{name}: {rel} is absent or never names {written if written != name else 'it'}")
        elif rel not in tracked or rel == CONTRACT_REL:
            findings.append(f"{name}: {rel} proves nothing: name the file that sets it, spelled as git lists it")
    owners = _open_owners(root)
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
    base = yaml.safe_load(base_text) or {}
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


def findings_for(root: Path, base_reader: Callable[[str], str | None]) -> tuple[list[str], int, int]:
    document, unparsed = parse_text((root / CONTRACT_REL).read_text(encoding="utf-8"), CONTRACT_REL)
    if unparsed:
        return unparsed, 0, 0
    contract = Contract.model_validate(document)
    rows = _settings(root)
    exports = {r["id"]: r.get("exports") or [] for r in rows}
    found, findings = _reads(contract, root)
    read = {name: f"{rel}:{line}" for rel, reads in found.items() for name, line in reads.names.items()}
    for site, names in contract.computed.items():
        if isinstance(names, list):
            read = {**dict.fromkeys(names, site), **read}
    in_workflows, hidden = _workflow_reads(contract, root)
    variables, elsewhere = {r["variable"] for r in rows if r.get("variable")}, {name for _, name in in_workflows}
    findings += _check_computed(contract, found) + _check_names(contract, read, variables, elsewhere)
    findings += hidden + _check_workflow_names(contract, in_workflows, rows) + _check_overrides(contract, root)
    findings += _check_rows(contract, exports, root) + _check_pending(contract, base_reader)
    return findings, len(read.keys() | elsewhere), sum(isinstance(names, str) for names in contract.computed.values())


@registry.register("validate_environment_reads", owner="platform")
def validate_environment_reads(
    failed: list[str], root: Path | None = None, base_reader: Callable[[str], str | None] | None = None
) -> None:
    """Fail if the Python under trees reads an environment name that no settings row and no contract row covers."""
    print(f"\n=== {_CHECK_LABEL} ({CONTRACT_REL}) ===")
    base = root if root is not None else _common.ROOT
    try:
        findings, count, unlisted = findings_for(base, base_reader or _marker_guard.default_base_reader)
    except (OSError, yaml.YAMLError, ValidationError, KeyError, TypeError, ValueError) as exc:
        failed.append(_CHECK_LABEL)
        print(f"  FAIL: {CONTRACT_REL} or {_SETTINGS_REL} is not readable: {exc}")
        registry.skipped(f"{CONTRACT_REL} not loadable")
        return
    if findings:
        failed.append(_CHECK_LABEL)
    for finding in findings:
        print(f"  FAIL: {finding}")
    if not findings:
        print(f"  PASS: all {count} environment names have one home; {unlisted} computed rows list no name.")
    registry.examined(count, unit="environment_names")
