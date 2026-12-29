"""Rule-source check (rec-4158; Decision 210 cl.3, cl.4): every contract-backed writer table keeps its rule declarations
well-formed, one-way and loosening-proof.

Scope is derived, never listed: each ops_tables key of config/lambda/ducklake/field_semantics.yaml that has
docs/contracts/<table>.yaml (the grammar and the ratchet read base and head together, so a PR removing a table and its
contract cannot escape the ratchet), plus the raw $ref baselines those contracts reach; the retired `enforced` key is
banned in every contract under docs/contracts/. Orchestration only: the grammar is _rule_grammar, the merge-base ratchet
is _rule_ratchet, and the ops_recommendations-only parity legs (ops.yaml write_time tests and the status vocabularies)
are _ops_rule_bindings -- the portal row-rule gate plan retires that last leg. Writer coverage is the conformance check's
(validate_write_time_enforcement_conformance). The git seam stays here so the helpers are git-free.
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from scripts import contract_rules
from scripts.checks import _common, registry
from scripts.checks.contracts import _exemption_owners, _ops_rule_bindings, _rule_grammar, _rule_ratchet
from scripts.checks.verification import _graduation_git
from scripts.paths import CONTRACTS_REL, current, role_rel

CHECK_REL = "scripts/checks/contracts/validate_ops_rule_source.py"


def _git(root: Path, *args: str) -> Any:
    return _common.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=root)


def resolve_base(root: Path) -> tuple[str | None, str]:
    result = _git(root, "merge-base", "HEAD", "origin/main")
    sha = result.stdout.strip()
    if result.returncode != 0 or not sha:
        return None, "no merge-base with origin/main resolves"
    return sha, ""


def _write_base(root: Path, base: str, rels: Iterable[str], dest: Path) -> dict[str, str]:
    """Copy every path that exists at the merge-base into dest through one git process; an absent path is left out."""
    try:
        blobs = _graduation_git.read_blobs_at_ref(base, list(dict.fromkeys(rels)), root)
    except _graduation_git.GraduationError as exc:
        raise ValueError(f"merge-base snapshot unreadable: {exc}") from exc
    for rel, text in blobs.items():
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / rel).write_text(text, encoding="utf-8")
    return blobs


def _base_snapshot(root: Path, base: str, dest: Path) -> None:
    """Materialise the merge-base's field_semantics, source registry, exemption owners, every in-scope contract and its $ref
    targets.

    Three git processes whatever the table count: the scope file and source-lineage, the registry files and contracts
    those name, the targets the contracts name."""
    semantics = _rule_ratchet.field_semantics_rel()
    owners = role_rel(_exemption_owners.ROLE)
    first = _write_base(root, base, (_rule_ratchet.LINEAGE_REL, owners, semantics), dest)
    lineage, text = first.get(_rule_ratchet.LINEAGE_REL), first.get(semantics)
    registry_files = contract_rules.registry_rels(contract_rules.parse_yaml(lineage) or {}) if lineage else []
    doc = contract_rules.parse_yaml(text) if text else None
    tables = ((doc or {}).get("ops_tables") or {}) if isinstance(doc, dict) else {}
    contracts = [f"{CONTRACTS_REL}/{table}.yaml" for table in tables]
    named = _write_base(root, base, (*registry_files, *contracts), dest)
    bodies = [named[rel] for rel in contracts if rel in named]
    refs: list[str] = []
    for body in bodies:
        contract = contract_rules.parse_yaml(body)
        for spec in ((contract or {}).get("fields") or {}).values() if isinstance(contract, dict) else ():
            ref = spec.get("$ref") if isinstance(spec, dict) else None
            if ref:
                refs.append(f"{CONTRACTS_REL}/{contract_rules.split_ref(ref)[0]}")
    _write_base(root, base, refs, dest)


def _base_has_check(root: Path, base: str) -> bool:
    return _git(root, "cat-file", "-e", f"{base}:{CHECK_REL}").returncode == 0


def _ratchet(root: Path, base: str) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        _base_snapshot(root, base, Path(tmp))
        return _rule_ratchet.ratchet_errors(Path(tmp), root)


def _declaration_errors(root: Path) -> tuple[list[str], int, int, dict[str, Any]]:
    errors: list[str] = []
    examined = 0
    recs: dict[str, Any] = {}
    tables = _rule_ratchet.in_scope_tables(root)
    try:
        errors.extend(_exemption_owners.stray_tables(root, tables))
    except ValueError as exc:
        errors.append(str(exc))
    for table in tables:
        try:
            fields, intents, table_class = _rule_grammar.read_table(table, root / CONTRACTS_REL, root)
        except _exemption_owners.ExemptionOwnersError as exc:
            errors.append(f"{table}: {exc}")
            continue
        except (ValueError, OSError) as exc:
            errors.append(f"{table}: contract unreadable: {exc}")
            continue
        errors.extend(_rule_grammar.grammar_errors(table, table_class, fields, intents, root))
        examined += sum(len(i) for i in intents.values())
        if table == "ops_recommendations":
            recs = {"fields": fields, "intents": intents}
    return errors, examined, len(tables), recs


@registry.register("validate_ops_rule_source", owner="platform")
def validate_ops_rule_source(failed: list[str], *, root: Path | None = None) -> None:
    """Fail on a malformed or loosened rule declaration, a retired `enforced` key, or ops.yaml/status vocabulary drift."""
    print("\n=== Ops rule source ===")
    root = root if root is not None else current().project_root
    errors, examined, table_count, recs = _declaration_errors(root)
    ban, scanned = _rule_grammar.enforced_ban_errors(root / CONTRACTS_REL)
    errors.extend(ban)
    if recs:
        try:
            errors.extend(_ops_rule_bindings.binding_errors(root, recs["fields"], recs["intents"]))
        except (OSError, SyntaxError, yaml.YAMLError) as exc:
            errors.append(f"parity inputs unreadable: {exc}")
    base, why = resolve_base(root)
    if base is None:
        print(f"  ratchet leg skipped: {why}")
    elif not _base_has_check(root, base):
        print("  ratchet dormant: the merge-base predates this check (installing PR, Decision 208 cl.1 absent arm)")
    else:
        try:
            errors.extend(_ratchet(root, base))
        except ValueError as exc:
            errors.append(f"ratchet: could not read the rule legs: {exc}")
    registry.examined(examined, unit="declared_rules")
    for err in errors:
        print(f"  FAIL: {err}")
        failed.append(f"Ops rule source: {err}")
    if not errors:
        print(
            f"  PASS: {examined} declared rule legs well-formed across {table_count} tables; no `enforced` key in {scanned} "
            "contracts; ops.yaml and status vocabularies agree."
        )
