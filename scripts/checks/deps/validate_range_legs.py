"""Evaluator of docs/contracts/full-tier-range.yaml's range_legs block (rec-5987, Decision 254, Decision 235).

Each full-tier check that judges a diff is classed per_commit (runs once per first-parent commit of a batched range, with
that commit's own code) or union (runs once over the batch's union diff). This check asserts the block is well formed,
that every diff-aware full-tier check is classified by a transitive census of its import closure, that a plan-reading
check is per_commit, and that per_commit never shrinks against the diff base.
"""

from __future__ import annotations

import ast
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import yaml

from scripts.checks import _common, registry
from scripts.checks._source_roots import require_source_roots
from scripts.checks.deps import validate_pre_glob_closure as _closure

_CONTRACT_REL = "docs/contracts/full-tier-range.yaml"
_CHECK_LABEL = "Range legs contract"
_HARNESS = frozenset({"scripts/checks/_common.py", "scripts/checks/_range_legs.py", "scripts/checks/_range_leg_runner.py"})
_BASE_NAMES = frozenset({"push_context_base", "status_diff_base", "get_changed_files", "get_status_aware_diff"})
_PLAN_NAMES = frozenset({"plan_paths_from_changed", "resolve_declared_plans", "_implementation_merge"})
_OWN_BASE_RE = re.compile(r"^(HEAD~1|HEAD\^|@~1)")
_PREFILTER = (
    *_BASE_NAMES,
    *_PLAN_NAMES,
    "HEAD~1",
    "HEAD^",
    "@~1",
    "GITHUB_EVENT_BEFORE",
    "import_module",
    "spec_from_file_location",
)


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None


def _names_of(node: ast.AST) -> set[str]:
    found: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            found.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            found.add(sub.attr)
        elif isinstance(sub, ast.alias):
            found.add(sub.name.rsplit(".", 1)[-1])
            if sub.asname:
                found.add(sub.asname)
    return found


def _literal_path(node: ast.AST, assigned: dict[str, ast.AST], depth: int = 0) -> str | None:
    """A repo-relative path built from string literals onto _common.ROOT, else None."""
    if depth > 6:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Attribute) and node.attr == "ROOT" or isinstance(node, ast.Name) and node.id == "ROOT":
        return ""
    if isinstance(node, ast.Name) and node.id in assigned:
        return _literal_path(assigned[node.id], assigned, depth + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left, right = _literal_path(node.left, assigned, depth + 1), _literal_path(node.right, assigned, depth + 1)
        return None if left is None or right is None else f"{left}/{right}".strip("/")
    if isinstance(node, ast.Call) and _call_name(node) == "joinpath" and isinstance(node.func, ast.Attribute):
        parts = [_literal_path(a, assigned, depth + 1) for a in node.args]
        base = _literal_path(node.func.value, assigned, depth + 1)
        return None if base is None or any(p is None for p in parts) else "/".join([base, *parts]).strip("/")  # type: ignore[list-item]
    return None


def _single_assignments(tree: ast.Module) -> dict[str, ast.AST]:
    counts: dict[str, int] = {}
    values: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            counts[node.targets[0].id] = counts.get(node.targets[0].id, 0) + 1
            values[node.targets[0].id] = node.value
    return {k: v for k, v in values.items() if counts[k] == 1}


def _scan(text: str, rel: str) -> tuple[bool, bool, set[str], int]:
    """(diff_aware, plan_reader, literal dynamic-load target modules, count of non-literal dynamic loads)."""
    if not any(token in text for token in _PREFILTER):
        return False, False, set(), 0
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError:
        return False, False, set(), 0
    names = _names_of(tree)
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    diff_aware = bool(names & _BASE_NAMES) or "GITHUB_EVENT_BEFORE" in consts
    if "git" in consts and any(_OWN_BASE_RE.match(c) for c in consts):
        diff_aware = True
    assigned = _single_assignments(tree)
    targets: set[str] = set()
    dynamic = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = _call_name(node)
        if called == "import_module" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                targets.add(arg.value)
            else:
                dynamic += 1
        elif called == "spec_from_file_location" and len(node.args) >= 2:
            path = _literal_path(node.args[1], assigned)
            if path and path.endswith(".py"):
                targets.add(path[:-3].replace("/", "."))
            else:
                dynamic += 1
    return diff_aware, bool(names & _PLAN_NAMES), targets, dynamic


@lru_cache(maxsize=None)
def _module_facts(rel: str, root: str) -> tuple[bool, bool, frozenset[str], int]:
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False, False, frozenset(), 0
    diff_aware, plan, targets, dynamic = _scan(text, rel)
    return diff_aware, plan, frozenset(targets), dynamic


def _walk_check(view, module: str, root: Path, declared: dict[str, str | None]) -> tuple[bool, bool, list[str]]:
    """(diff_aware, plan_reader, undeclared dynamic-load modules) over `module`'s closure plus literal dynamic targets."""
    seen: set[str] = set()
    roots = [module]
    diff_aware = plan = False
    undeclared: list[str] = []
    sources = require_source_roots(root)
    while roots:
        current = roots.pop()
        if current in seen:
            continue
        fresh = (_closure._closure_modules(view, current) or {current}) - seen
        seen |= fresh
        for member in sorted(fresh):
            rel = _closure._module_to_repo_path(member, root, sources)
            if rel is None or rel in _HARNESS:
                continue
            aware, reader, targets, dynamic = _module_facts(rel, str(root))
            diff_aware |= aware
            plan |= reader
            roots.extend(t for t in targets if t not in seen)
            if dynamic and member not in declared:
                undeclared.append(member)
            elif dynamic and declared[member]:
                roots.append(declared[member])  # type: ignore[arg-type]
    return diff_aware, plan, undeclared


def _check_block(block: object, full_tier: set[str]) -> list[str]:
    if not isinstance(block, dict):
        return ["range_legs is missing or not a mapping"]
    errors: list[str] = []
    lists: dict[str, list[str]] = {}
    for key in ("per_commit", "union"):
        value = block.get(key)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value) or len(set(value)) != len(value):
            errors.append(f"range_legs.{key} is not a list of unique strings")
        else:
            lists[key] = value
    if block.get("enforced_by") != "validate_range_legs":
        errors.append("range_legs.enforced_by is not validate_range_legs")
    dyn = block.get("dynamic_loads")
    if not isinstance(dyn, list) or not all(
        isinstance(d, dict) and isinstance(d.get("module"), str) and "target" in d and d.get("basis") for d in dyn
    ):
        errors.append("range_legs.dynamic_loads is not a list of {module, target, basis}")
    elif len({(d["module"], d["target"]) for d in dyn}) != len(dyn):
        errors.append("range_legs.dynamic_loads repeats a module/target pair")
    res = block.get("residuals")
    if not isinstance(res, list) or not res or not all(isinstance(r, dict) and r.get("id") and r.get("rec") for r in res):
        errors.append("range_legs.residuals is not a non-empty list of {id, rec}")
    elif len({r["id"] for r in res}) != len(res):
        errors.append("range_legs.residuals repeats an id")
    for key, names in lists.items():
        errors.extend(f"range_legs.{key} names {n}, not a full-tier check" for n in names if n not in full_tier)
    if len(lists) == 2:
        errors.extend(f"{n} is in both per_commit and union" for n in sorted(set(lists["per_commit"]) & set(lists["union"])))
    return errors


def _base_per_commit(root: Path) -> tuple[list[str] | None, str | None]:
    """(per_commit names at the diff base, None) | (None, NOTE) | raises ValueError on a malformed or unresolvable base."""
    base = _common.push_context_base(root) or "origin/main"
    shown = subprocess.run(
        ["git", "show", f"{base}:{_CONTRACT_REL}"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if shown.returncode != 0:
        exists = subprocess.run(
            ["git", "rev-parse", "--verify", "-q", f"{base}^{{commit}}"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if exists.returncode != 0:
            raise ValueError(f"diff base {base!r} does not resolve")
        return None, f"base {base[:8]} has no contract file"
    data = yaml.safe_load(shown.stdout) or {}
    block = data.get("range_legs") if isinstance(data, dict) else None
    if block is None:
        return None, f"base {base[:8]} has no range_legs block (the introducing change)"
    names = block.get("per_commit") if isinstance(block, dict) else None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError("base range_legs block is present but malformed")
    return names, None


def _audit(root: Path) -> list[str]:
    contract = yaml.safe_load((root / _CONTRACT_REL).read_text(encoding="utf-8")) or {}
    block = contract.get("range_legs") if isinstance(contract, dict) else None
    entries = {e.name: e for e in registry._ALL_ENTRIES.values() if e.full_segment is not None}
    errors = _check_block(block, set(entries))
    if errors:
        return errors
    assert isinstance(block, dict)  # _check_block returned no errors
    per_commit, union = set(block["per_commit"]), set(block["union"])
    declared = {d["module"]: d["target"] for d in block["dynamic_loads"]}
    view = _closure._closure_view(root)
    findings: list[str] = []
    for name in sorted(entries):
        diff_aware, plan, undeclared = _walk_check(view, entries[name].module, root, declared)
        for module in undeclared:
            findings.append(f"{name}: undeclared non-literal dynamic load in {module} (add it to range_legs.dynamic_loads)")
        if plan and name not in per_commit:
            findings.append(f"{name}: reads plans, so it must be per_commit")
        elif diff_aware and name not in per_commit | union:
            findings.append(f"{name}: judges a diff but is in neither per_commit nor union")
    findings.extend(
        f"dynamic_loads entry {m} no longer matches a non-literal load"
        for m in sorted(declared)
        if not _module_has_dynamic(m, root)
    )
    try:
        base_names, _note = _base_per_commit(root)
    except ValueError as exc:
        findings.append(f"never-shrink: {exc}")
    else:
        if base_names is not None:
            findings.extend(
                f"per_commit dropped {n} against the base" for n in sorted(set(base_names) - per_commit) if n in entries
            )
    return findings


def _module_has_dynamic(module: str, root: Path) -> bool:
    rel = _closure._module_to_repo_path(module, root)
    return rel is not None and _module_facts(rel, str(root))[3] > 0


@registry.register("validate_range_legs", owner="platform")
def validate_range_legs(failed: list[str]) -> None:
    """Fail on a malformed range_legs block, an unclassified diff-aware full-tier check, a plan reader in union, or a
    per_commit name dropped against the base. Decision 170: examined(checks censused) or skipped(reason) on every exit."""
    print("\n=== Range legs contract (rec-5987) ===")
    root = _common.ROOT
    try:
        findings = _audit(root)
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
        print(f"FAIL: could not audit: {type(exc).__name__}: {exc}")
        registry.skipped(f"range_legs audit could not run: {type(exc).__name__}")
        failed.append(_CHECK_LABEL)
        return
    if findings:
        for line in findings:
            print(f"  - {line}")
        registry.failure_detail(findings)
        registry.examined(1, unit="contracts")
        failed.append(f"{_CHECK_LABEL}: {len(findings)} finding(s)")
        return
    registry.examined(len([e for e in registry._ALL_ENTRIES.values() if e.full_segment is not None]), unit="full_tier_checks")
