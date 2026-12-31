"""Read-only plan scope registration-closure engine plus its advisory CLI (plan-obligation-closure).

Derives which of the project's `registration_surfaces` obligations (the file of path role plan_obligation_rows)
a plan's `scope` rows have or have not satisfied. Holds no second copy of the obligation map --
every rule (trigger pattern, required companion paths) is read from that file at check time,
never hardcoded here. docs/contracts/plan-obligations.yaml holds the grammar of a rule.

Reads plans as PLAIN YAML (schema_version/plan_type/scope only), not through the strict
scripts.roadmap.plan_document.PlanDocument loader: registration closure is structurally derivable
from those three fields alone, and validate_plan_documents already separately owns full-schema
validity. This also lets the engine evaluate a minimal in-memory fixture dict (the graduated VP
steps in this plan build fixtures from inline dicts, not full PlanDocument-valid ones) without
tripping on unrelated required fields.

Exception-contained throughout: scripts/checks/validation_result.py calls a check's function with
no try/except, so an unhandled raise here would abort the whole --pre/full tier and skip
write_completed_visible, destroying CI-RCA's attribution substrate. A missing/malformed contract
or an unreadable/malformed plan yields a reported finding string, never an exception.

The sole registered check (scripts/checks/roadmap/validate_plan_scope_closure.py) is a thin
delegate over this module's `evaluate_plan`/`net_new_v4_implementation_plan_paths`. This module
also exposes an advisory CLI: `bin/venv-python -m scripts.roadmap.plan_obligations --plan <path>`
always exits 0, including when the plan has unmet obligations -- the registered check is the
gate, this CLI is a report.

Derived findings (companions and headroom computed from repo state, rows in the same contract's
`derived_findings`) live in scripts/roadmap/plan_lint: evaluate_plan appends its gating lines,
build_report prints its advisory ones.
"""

from __future__ import annotations

import argparse
import sys
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

import yaml

from scripts.checks import _common
from scripts.paths import ProjectRootNotFound, contract_rel, contract_schema, role, role_rel
from scripts.roadmap import plan_decision_drafts, plan_lint, plan_rule_triggers

ROOT: Path
_CONTRACT_PATH: Path | Traversable


def _lazy_attr(name: str) -> Path | Traversable:
    if name == "ROOT":
        return _common.ROOT
    if name == "_CONTRACT_PATH":
        return contract_schema("plan-obligations.yaml")
    if name == "_RULES_PATH":
        return role("plan_obligation_rows")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if not TYPE_CHECKING:
    __getattr__ = _lazy_attr


def _root() -> Path:
    return sys.modules[__name__].ROOT


def _contract_path() -> Path | Traversable:
    return sys.modules[__name__]._CONTRACT_PATH


def _rules_path() -> Path:
    return sys.modules[__name__]._RULES_PATH


# The schema_version floor a plan must meet before this check evaluates it at all -- mirrors
# validate_plan_documents' own _MIN_NEW_PLAN_SCHEMA_VERSION grandfathering precedent. 65 of 329
# existing plans create a check while omitting an obligated row (7 of them at v4); without this
# floor plus the net-new-in-diff gate below, every one of them would red on first touch.
MIN_SCHEMA_VERSION = 4
_IMPLEMENTATION = "IMPLEMENTATION"
_KIND_TEST_KEYS = ("test", "direction_when", "mechanism_when", "tie_break")


def _load_surfaces(rules_path: Path | None) -> tuple[dict[str, Any], str | None]:
    """The `registration_surfaces` mapping of the project's rows file and an error, never a raise. Only an explicit {}
    means that the project has no rule; a missing file, a missing or null key and any other shape are an error."""
    unresolved = "no path for the file of path role plan_obligation_rows"
    try:
        path = rules_path if rules_path is not None else _rules_path()
    except ValueError as exc:
        return {}, f"{unresolved}: {exc}"
    except ProjectRootNotFound as exc:
        return {}, f"{unresolved}: {exc}"
    data, error = _read_mapping(path)
    if data is None:
        return {}, error
    surfaces = data.get("registration_surfaces")
    if not isinstance(surfaces, dict):
        return {}, f"{path} is missing a 'registration_surfaces' mapping ({{}} when the project has no rule)"
    return surfaces, None


def load_obligation_map(rules_path: Path | None = None) -> tuple[list[dict[str, Any]], str | None]:
    """The rules of the project's rows file. Returns (rules, error) -- never raises (_load_surfaces)."""
    surfaces, error = _load_surfaces(rules_path)
    return [rule for rule in surfaces.values() if isinstance(rule, dict)], error


def _read_mapping(path: Path | Traversable) -> tuple[dict[str, Any] | None, str | None]:
    """Plain YAML read of a plan or a rows file -- never raises. Returns (data, error)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"could not read {path}: {exc}"
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        return None, f"could not parse {path}: {exc}"
    if not isinstance(data, dict):
        return None, f"{path} is not a YAML mapping"
    return data, None


def _scope_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    scope = data.get("scope")
    if not isinstance(scope, list):
        return []
    rows: list[dict[str, str]] = []
    for row in scope:
        if isinstance(row, dict) and isinstance(row.get("file"), str) and isinstance(row.get("action"), str):
            rows.append(row)
    return rows


def _is_grandfathered(data: dict[str, Any]) -> bool:
    schema_version = data.get("schema_version")
    meets_floor = isinstance(schema_version, int) and schema_version >= MIN_SCHEMA_VERSION
    return not (meets_floor and data.get("plan_type") == _IMPLEMENTATION)


def _requirement_options(requirement: dict[str, Any], groups: dict[str, str]) -> list[str]:
    """The path_template and its alternatives formatted with `groups`; empty when the entry cannot be derived."""
    template = requirement.get("path_template")
    if not isinstance(template, str) or not template:
        return []
    try:
        return [template.format(**groups), *(t.format(**groups) for t in requirement.get("alternatives") or [])]
    except (KeyError, IndexError, AttributeError):
        return []


def _derive_findings(scope: list[dict[str, str]], rules: list[dict[str, Any]]) -> list[str]:
    """Which rule-declared companion paths are absent from `scope`.

    Each rule names a `trigger` (plan_rule_triggers matches it, reading any listing in this checkout, as the rules are)
    and a `requires` list of `path_template` strings formatted with the trigger's regex capture groups. A required path
    missing from the scope's file set is one finding, naming the missing path and the triggering row. `rule.reason`
    (falling back to "a new check module" for a rule that omits it) is formatted into the finding message so a
    non-check-module trigger (e.g. new_workflow_file) reads correctly. A listing that cannot be read is a finding too.
    """
    scope_files = {row["file"] for row in scope}
    findings: list[str] = []
    for rule in rules:
        requirements = rule.get("requires")
        if not isinstance(requirements, list):
            continue
        reason = rule.get("reason")
        if not isinstance(reason, str) or not reason:
            reason = "a new check module"
        hits, problems = plan_rule_triggers.hits(rule, scope, _root())
        findings.extend(f"the rule for {reason} was not evaluated: {problem}" for problem in problems)
        for row, match in hits:
            groups = match.groupdict()
            for requirement in requirements:
                if not isinstance(requirement, dict):
                    continue
                options = _requirement_options(requirement, groups)
                if options and not scope_files.intersection(options):
                    label = requirement.get("label", options[0])
                    named = " or ".join(options)
                    findings.append(f"missing {label} ({named}) -- required because {row['file']} is {reason}")
    return findings


def _iter_enforced_elsewhere_entries(
    rules: dict[str, Any],
) -> Iterator[tuple[str, dict[str, Any], Any]]:
    """Yield (rule_name, rule, raw_entry) for every rule's `enforced_elsewhere` list member,
    whatever its shape -- callers validate/format the entry, this only walks the contract."""
    for rule_name, rule in rules.items():
        if not isinstance(rule, dict):
            continue
        entries = rule.get("enforced_elsewhere")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            yield rule_name, rule, entry


def _requires_grammar_findings(rule_name: str, rule: dict[str, Any]) -> list[str]:
    """G1 (requires side): every `requires` entry carries a non-empty `path_template`."""
    findings: list[str] = []
    requirements = rule.get("requires")
    if not isinstance(requirements, list):
        return findings
    for requirement in requirements:
        if not isinstance(requirement, dict):
            continue
        label = requirement.get("label", "<unlabeled>")
        if not requirement.get("path_template"):
            findings.append(
                f"{rule_name}: requires entry {label!r} carries no path_template "
                "(G1: a requires row must name a derivable companion path)"
            )
        alternatives = requirement.get("alternatives")
        if alternatives is not None and not (
            isinstance(alternatives, list) and alternatives and all(isinstance(a, str) and a for a in alternatives)
        ):
            findings.append(
                f"{rule_name}: requires entry {label!r} alternatives must be a non-empty list of non-empty strings"
            )
    return findings


def _enforced_by_grammar_findings(
    rule_name: str, label: str, enforced_by: Any, all_checks: Any, sequenced_names: set[str]
) -> list[str]:
    """G2/G3: `enforced_by` must resolve in registry.all_checks() AND be dispatched."""
    if not isinstance(enforced_by, str) or not enforced_by:
        return [
            (
                f"{rule_name}: enforced_elsewhere entry {label!r} names no enforced_by "
                "(G2: enforced_by must resolve in registry.all_checks())"
            )
        ]
    if enforced_by not in all_checks:
        return [
            (
                f"{rule_name}: enforced_elsewhere entry {label!r} names enforced_by={enforced_by!r}, "
                "which is not a registered check (G2: enforced_by must resolve in registry.all_checks())"
            )
        ]
    if enforced_by not in sequenced_names:
        return [
            (
                f"{rule_name}: enforced_elsewhere entry {label!r} names enforced_by={enforced_by!r}, "
                "which is registered but dispatched in neither pre_sequence() nor full_sequence() "
                "(G3: an enforcer that never runs can never fail anything)"
            )
        ]
    return []


def _enforced_elsewhere_entry_findings(
    rule_name: str, trigger_action: Any, entry: Any, all_checks: Any, sequenced_names: set[str]
) -> list[str]:
    """G1 (enforced_elsewhere side) + G2 + G3 + G4 + G5 for one enforced_elsewhere entry."""
    if not isinstance(entry, dict):
        return [f"{rule_name}: enforced_elsewhere entry is not a mapping"]
    label = entry.get("label", "<unlabeled>")
    findings: list[str] = []

    # G1: an enforced_elsewhere entry must carry no path_template.
    if entry.get("path_template"):
        findings.append(
            f"{rule_name}: enforced_elsewhere entry {label!r} carries a path_template "
            "(G1: a derivable companion path makes it a requires row, not enforced_elsewhere)"
        )

    findings.extend(_enforced_by_grammar_findings(rule_name, label, entry.get("enforced_by"), all_checks, sequenced_names))

    # G4: why_not_a_scope_row present and non-empty.
    why = entry.get("why_not_a_scope_row")
    if not isinstance(why, str) or not why.strip():
        findings.append(f"{rule_name}: enforced_elsewhere entry {label!r} carries no non-empty why_not_a_scope_row (G4)")

    # G5: declared fires_on must contain the enclosing rule's trigger.action -- a
    # declaration-consistency guard, not a reachability proof (see validate_obligation_grammar's
    # own docstring): it only checks what the author states, not whether an enforcer satisfying
    # G2/G3 can actually fire for this trigger's action.
    fires_on = entry.get("fires_on")
    if not isinstance(fires_on, list) or trigger_action not in fires_on:
        findings.append(
            f"{rule_name}: enforced_elsewhere entry {label!r} declares fires_on={fires_on!r}, "
            f"which omits the enclosing rule's trigger.action={trigger_action!r} "
            "(G5: a Modify-only enforcer is not admissible under a Create-only rule)"
        )

    return findings


def _rows_in_contract(contract_path: Path | Traversable) -> list[str]:
    data, error = _read_mapping(contract_path)
    if data is None:
        return [str(error)]
    return [
        f"{contract_path} holds {key}, which belongs in the file of path role plan_obligation_rows"
        for key in ("registration_surfaces", "frozen_companions")
        if key in data
    ]


def validate_obligation_grammar(
    rules_path: Path | None = None, *, contract_path: Path | Traversable | None = None
) -> list[str]:
    """Hold the project's registration rules to the grammar docs/contracts/plan-obligations.yaml states
    (registration_rules) -- never raises; a malformed rows file yields findings, never an exception. A rule put back in
    the contract is a finding too; with a rules_path of its own a caller passes the contract to have it looked at.

    Three shapes are checked (delegated to helpers to keep this function's own branch count low):
      - every `requires` entry carries a non-empty `path_template` (it names a derivable
        companion path) -- `_requires_grammar_findings`;
      - a trigger's `uncovered_by`, when it has one -- `plan_rule_triggers.uncovered_by_problems`;
      - every `enforced_elsewhere` entry is admissible only when all FIVE guards hold: G1 it
        carries NO `path_template` (a derivable companion path makes it a requires row instead);
        G2 `enforced_by` names a check that resolves in `registry.all_checks()`; G3 `enforced_by`
        is actually dispatched (present in `registry.pre_sequence()` or `registry.full_sequence()`
        -- an enforcer that never runs can never fail anything, so "enforced elsewhere" would be a
        false claim); G4 `why_not_a_scope_row` is present and non-empty; G5 the entry's declared
        `fires_on` list contains the enclosing rule's `trigger.action` -- a DECLARATION-CONSISTENCY
        guard (not a reachability proof) -- `_enforced_elsewhere_entry_findings`.

    `registry` is imported here, at CHECK-BODY time, never at this module's own import time:
    every check module does `from scripts.checks import registry`, so an import-time call from
    this module (imported by scripts.checks.roadmap.validate_plan_scope_closure) would be a
    genuine circular import.
    """
    from scripts.checks import registry  # noqa: PLC0415

    if contract_path is None and rules_path is None:
        contract_path = _contract_path()
    findings = _rows_in_contract(contract_path) if contract_path is not None else []
    surfaces, error = _load_surfaces(rules_path)
    if error:
        return [*findings, error]

    for rule_name, rule in surfaces.items():
        if not isinstance(rule, dict):
            findings.append(f"{rule_name}: rule is not a mapping")
            continue
        findings.extend(_requires_grammar_findings(rule_name, rule))
        findings.extend(f"{rule_name}: {p}" for p in plan_rule_triggers.uncovered_by_problems(rule.get("trigger")))

    all_checks = registry.all_checks()
    sequenced_names = {step.name for step in registry.pre_sequence()} | {step.name for step in registry.full_sequence()}

    for rule_name, rule, entry in _iter_enforced_elsewhere_entries(surfaces):
        trigger = rule.get("trigger")
        trigger_action = trigger.get("action") if isinstance(trigger, dict) else None
        findings.extend(_enforced_elsewhere_entry_findings(rule_name, trigger_action, entry, all_checks, sequenced_names))

    return findings


def _derive_enforced_elsewhere_pointers(scope: list[dict[str, str]], rules: dict[str, Any]) -> list[str]:
    """For every scope row whose trigger fires, name the rule's declared
    `enforced_elsewhere` pointers -- report-only, NEVER a `failed` finding (the obligation is file
    content inside the triggering row's own file, so no scope row could ever satisfy it)."""
    pointers: list[str] = []
    for rule_name, rule in rules.items():
        if not isinstance(rule, dict):
            continue
        entries = rule.get("enforced_elsewhere")
        if not isinstance(entries, list) or not entries:
            continue
        for row, _match in plan_rule_triggers.hits(rule, scope, _root())[0]:
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                label = entry.get("label", "<unlabeled>")
                enforced_by = entry.get("enforced_by", "<unknown>")
                pointers.append(
                    f"{row['file']} ({rule_name}) obligates {label!r}, enforced elsewhere by "
                    f"{enforced_by} -- not a scope-row requirement, see {role_rel('plan_obligation_rows')}"
                )
    return pointers


def _derive_lint(data: dict[str, Any], data_root: Path | None, *, report: bool) -> plan_lint.LintResult:
    data_only: dict[str, Any] = {}
    if data_root is not None:
        data_only = {
            "contract_path": _root() / contract_rel("plan-obligations.yaml"),
            "rules_root": _root(),
            "data_only": True,
        }
    return plan_lint.derive(data, data_root or _root(), report=report, **data_only)


def evaluate_plan(path: Path, rules: list[dict[str, Any]] | None = None, *, data_root: Path | None = None) -> list[str]:
    """Evaluate one plan file's scope against the obligation map. Never raises.

    Grandfathers (returns []) any plan below MIN_SCHEMA_VERSION or not plan_type IMPLEMENTATION.
    An unreadable/unparseable plan becomes a single finding string rather than propagating.
    """
    data, error = _read_mapping(path)
    if error or data is None:
        return [f"{path.name}: {error}"]
    if _is_grandfathered(data):
        return []
    if rules is None:
        rules, rule_error = load_obligation_map()
        if rule_error:
            return [f"{path.name}: {rule_error}"]
    findings = _derive_findings(_scope_rows(data), rules)
    findings.extend(_derive_lint(data, data_root, report=False).gating)
    return [f"{path.name}: {finding}" for finding in findings]


def net_new_v4_implementation_plan_paths() -> list[Path]:
    """Net-new (git status A) docs/plans/PLAN-*.yaml paths, schema_version >= MIN_SCHEMA_VERSION
    and plan_type IMPLEMENTATION -- derived from the status-aware git diff, NEVER a docs/plans/
    glob (validate_plan_documents globs the whole 329-plan corpus at ~6.24s per call; this
    function must stay one hop, not a directory walk).
    """
    paths: list[Path] = []
    for status, rel_path in _common.get_status_aware_diff():
        if status != "A" or not _common.PLAN_PATH_RE.match(rel_path):
            continue
        candidate = _root() / rel_path
        data, error = _read_mapping(candidate)
        if error or data is None or _is_grandfathered(data):
            continue
        paths.append(candidate)
    return paths


def build_report(path: Path, *, data_root: Path | None = None) -> str:
    """Advisory, human-readable report for one plan path. Never raises.

    Always emits both sections: the gating `requires` findings (or "no unmet ... obligations"),
    PLUS an `enforced_elsewhere` pointer section whenever a rule's trigger matches a scope row --
    including when the plan has zero unmet `requires` findings, since a closure-complete plan can
    still owe a non-scope-row obligation (e.g. the Decision 170 accounting declaration). The
    pointer section is report-only: it never feeds the registered check's gating verdict.
    """
    findings = evaluate_plan(path, data_root=data_root)
    if not findings:
        lines = [
            (
                f"{path}: no unmet registration obligations "
                f"(or plan is grandfathered / below schema_version {MIN_SCHEMA_VERSION})."
            )
        ]
    else:
        lines = [f"{path}: {len(findings)} unmet registration obligation(s):"]
        lines.extend(f"  - {finding}" for finding in findings)

    data, error = _read_mapping(path)
    if not error and data is not None and not _is_grandfathered(data):
        pointers = _derive_enforced_elsewhere_pointers(_scope_rows(data), _load_surfaces(None)[0])
        if pointers:
            lines.append(f"{path}: {len(pointers)} obligation(s) enforced elsewhere (never gating):")
            lines.extend(f"  - {pointer}" for pointer in pointers)

    if not error and data is not None and not _is_grandfathered(data):
        advisory = _derive_lint(data, data_root, report=True).advisory
        if advisory:
            lines.append(f"{path}: derived findings (advisory, never gating):")
            lines.extend(f"  - {line}" for line in advisory)

    lines.extend(plan_decision_drafts.report_for_plan(path, data_root))
    return "\n".join(lines)


def _blind_drafts(plan: str) -> str:
    """The kind test, then each drafted Decision without its kind mapping, separated by '---' (nothing else)."""
    try:
        contract = yaml.safe_load((_root() / contract_rel("decision-kind.yaml")).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        contract = {}
    head = [f"{key}: {' '.join(str(contract.get(key, '')).split())}" for key in _KIND_TEST_KEYS]
    drafts = [plan_decision_drafts.blind_text(e["block"]).strip() for e in plan_decision_drafts.drafted_entries(plan, _root())]
    return "\n---\n".join(["\n".join(head), *drafts])


def main(argv: list[str] | None = None) -> int:
    """Advisory CLI. ALWAYS exits 0, including on unmet obligations -- the registered check
    (validate_plan_scope_closure) is the gate this report only informs."""
    parser = argparse.ArgumentParser(description="Plan registration-obligation report (advisory; always exits 0)")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--plan", help="Path to a docs/plans/PLAN-{slug}.yaml file")
    which.add_argument("--decision-draft", help="Path to a drafted Decision file: print its decision_drafts section only")
    which.add_argument("--blind-drafts", help="Path to a plan: print the kind test and each drafted Decision without its kind")
    args = parser.parse_args(argv)
    if args.blind_drafts:
        print(_blind_drafts(args.blind_drafts))
    elif args.decision_draft:
        print("\n".join(plan_decision_drafts.report_for_draft(args.decision_draft)))
    else:
        print(build_report(Path(args.plan)))
    return 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    sys.exit(main())
