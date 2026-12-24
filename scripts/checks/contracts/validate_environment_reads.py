"""validate_environment_reads (rec-6725, Decision 224 cl.6): every environment name the repository's Python reads is a
settings row's variable in docs/contracts/project-configuration.yaml or a row of docs/contracts/environment-reads.yaml.

Fails closed on a contract or settings file it cannot read: YAML that does not parse, a repeated, unknown or missing
key, a wrong-typed or blank value, no tree, a supplied prefix that is not an upper-case word and an underscore.

Fails on: a name read with no home, or with two; a row that names a variable nothing reads; a deploy_output or
process_handoff row whose file is absent or never names the variable; a vendor_inputs row whose settings row does not
export the variable, or whose basis is no clause of an existing Decision; a pending owner that does not resolve or is a
closed roadmap item, or a pending name the base's list lacks; a read whose name does not resolve and whose function has
no computed row, or a computed row for a function that makes none; a tree that holds no Python file; a file that names
the environment and does not parse. A settings row's exports never cover a read (cl.3). An unreachable origin/main skips
only the pending comparison, and says so. _environment_read_scan.py states what a read is and the forms it does not see.
Shell, workflow and Terraform reads are rec-6727's.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from scripts.checks import _common, _marker_guard, registry
from scripts.checks.contracts._environment_read_scan import ModuleReads, scan
from scripts.checks.contracts.release_table import tracked_paths
from scripts.checks.contracts.validate_ports_contract import _dec_numbers
from scripts.paths import contract_rel, role_rel
from scripts.platform_roadmap_state import load as load_roadmap
from scripts.settings.schema import parse_text

CONTRACT_REL = contract_rel("environment-reads.yaml")
_SETTINGS_REL = contract_rel("project-configuration.yaml")
_CHECK_LABEL = "Environment reads"
_CLAUSE = re.compile(r"otl-(\d+)#c\d+")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_Prefix = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]*_$")]


class VendorInput(_Strict):
    row: _Text
    basis: _Text


class Contract(_Strict):
    contract: dict[str, object]
    amendment_log: list[dict[str, object]]
    semantics: dict[str, _Text]
    trees: Annotated[list[_Text], Field(min_length=1)]
    supplied_prefixes: dict[_Prefix, _Text]
    supplied_fact: dict[str, _Text]
    deploy_output: dict[str, _Text]
    process_handoff: dict[str, _Text]
    vendor_inputs: dict[str, VendorInput]
    pending: dict[str, _Text]
    computed: dict[str, Annotated[list[_Text], Field(min_length=1)] | _Text]

    def names(self) -> Counter[str]:
        sections = (self.supplied_fact, self.deploy_output, self.process_handoff, self.vendor_inputs, self.pending)
        return Counter(name for section in sections for name in section)


def _settings(root: Path) -> tuple[set[str], dict[str, list[str]]]:
    rows = yaml.safe_load((root / _SETTINGS_REL).read_text(encoding="utf-8"))["settings"]
    return {r["variable"] for r in rows if r.get("variable")}, {r["id"]: r.get("exports") or [] for r in rows}


def _reads(contract: Contract, root: Path) -> tuple[dict[str, ModuleReads], list[str]]:
    paths = [
        p for p in tracked_paths(root) if p.endswith(".py") and p.startswith(tuple(contract.trees)) and (root / p).is_file()
    ]
    findings = [f"tree {t} holds no Python file" for t in contract.trees if not any(p.startswith(t) for p in paths)]
    sources = {}
    for p in paths:
        try:
            sources[p] = (root / p).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{p} is not UTF-8, so its reads are unknown")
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


def _check_names(contract: Contract, read: dict[str, str], variables: set[str]) -> list[str]:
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
    findings += [f"{name} is listed and nothing reads it: remove the row" for name in declared if name not in read]
    return findings


def _open_owners(root: Path) -> set[str]:
    """The roadmap items, and their criteria as item:criterion, that are still open."""
    items = [i for i in load_roadmap(root / role_rel("roadmap")).tier_items if i.status not in ("complete", "reserved")]
    return {i.id for i in items} | {f"{i.id}:{c.id}" for i in items for c in i.exit_criteria if c.status == "open"}


def _check_rows(contract: Contract, exports: dict[str, list[str]], root: Path) -> list[str]:
    findings = []
    for name, rel in [*contract.deploy_output.items(), *contract.process_handoff.items()]:
        path = root / rel
        whole = rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])"
        if not path.is_file() or not re.search(whole, path.read_text(encoding="utf-8", errors="replace")):
            findings.append(f"{name}: {rel} is absent or never names it")
    owners, decisions = _open_owners(root), _dec_numbers(root)
    for name, row in contract.vendor_inputs.items():
        if name not in exports.get(row.row, []):
            findings.append(f"vendor_inputs {name}: settings row {row.row} does not export it")
        clause = _CLAUSE.fullmatch(row.basis)
        if clause is None or int(clause[1]) not in decisions:
            findings.append(f"vendor_inputs {name}: basis {row.basis} is no clause (otl-N#cN) of an existing Decision")
    return findings + [
        f"pending {name}: owner {owner} is no rec and no open roadmap item or criterion"
        for name, owner in contract.pending.items()
        if not re.fullmatch(r"rec-\d+", owner) and owner not in owners
    ]


def _check_pending(contract: Contract, base_reader: Callable[[str], str | None]) -> list[str]:
    base_text = base_reader(CONTRACT_REL)
    if base_text is None:
        if base_reader(_SETTINGS_REL) is None:
            print("  SKIP (pending only shrinks): origin/main unreachable (advisory locally, authoritative in CI).")
        return []
    known = (yaml.safe_load(base_text) or {}).get("pending") or {}
    return [f"pending {name} is new: give it a home, the list only shrinks" for name in contract.pending if name not in known]


def findings_for(root: Path, base_reader: Callable[[str], str | None]) -> tuple[list[str], int, int]:
    document, unparsed = parse_text((root / CONTRACT_REL).read_text(encoding="utf-8"), CONTRACT_REL)
    if unparsed:
        return unparsed, 0, 0
    contract = Contract.model_validate(document)
    variables, exports = _settings(root)
    found, findings = _reads(contract, root)
    read = {name: f"{rel}:{line}" for rel, reads in found.items() for name, line in reads.names.items()}
    for site, names in contract.computed.items():
        if isinstance(names, list):
            read = {**dict.fromkeys(names, site), **read}
    findings += _check_computed(contract, found) + _check_names(contract, read, variables)
    findings += _check_rows(contract, exports, root) + _check_pending(contract, base_reader)
    return findings, len(read), sum(isinstance(names, str) for names in contract.computed.values())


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
