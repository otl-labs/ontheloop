"""Completeness and shape gate for docs/contracts/release-classification.yaml (rec-5563).

Legs: (1) shape, (2) sorted, (3) completeness (every tracked or new untracked path resolves), (4) stale rows,
(5) redundant rows, (6) pins equal the split and candidate row counts, and a pin rises against the base only when a
new or changed split or candidate row names a rec that already owns a same-kind row there, and (7) reasons: every
repository_only row that overrides a shipping directory default carries one checked reason (rec-6020). The import and
wheel-contents legs are later recs (rec-5814, rec-5593); the path-read leg is validate_file_location_roots'
repository-path counter (scripts/checks/hygiene/_repo_paths.py), not this check. Never raises.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import release_table
from scripts.checks.contracts.release_table import Row, Table

BUCKETS = ("core_engine", "release_schema_defaults", "init_scaffold", "optional_profile", "repository_only")
REQUIRED_EXACT_ONLY = (".claude/commands/", ".claude/skills/", "docs/contracts/")
TABLE_KEYS = ("buckets", "row_grammar", "exact_only", "pins", "reason_bases", "reasons", "directories", "files")
_REC_RE = re.compile(r"^rec-[0-9]+$")
_PIN_KEYS = {"split_max": "split", "candidate_max": "candidate"}
_UNTIL_KEYS = ("rec", "tier_item", "audit_row")
_NO_UNTIL_BASES = ("one_off", "repository_instance_data")
_WHY_MAX = 120
ROADMAP_RELS = ("docs/ROADMAP-PLATFORM.yaml", "docs/ROADMAP-PLATFORM-ARCHIVE.yaml")
AUDIT_REL = "audits/release-boundary-79f93f087.yaml"


def _row_problems(key: str, row: Row, order: list[str]) -> list[str]:
    out: list[str] = []
    if row.rec is not None and not _REC_RE.match(row.rec):
        out.append(f"{key}: rec {row.rec!r} is not rec-N")
    if row.kind == "bucket":
        if row.bucket not in BUCKETS:
            out.append(f"{key}: unknown bucket {row.bucket!r}")
    elif row.kind == "split":
        unknown = [p for p in row.parts if p not in BUCKETS]
        if unknown:
            out.append(f"{key}: split part(s) {unknown} are not buckets")
        elif len(set(row.parts)) < 2 or len(set(row.parts)) != len(row.parts):
            out.append(f"{key}: split needs two or more distinct buckets")
        elif list(row.parts) != sorted(row.parts, key=order.index):
            out.append(f"{key}: split parts must follow the buckets key order")
    elif row.bucket not in BUCKETS or row.bucket == "repository_only":
        out.append(f"{key}: candidate must name a shipping bucket, not {row.bucket!r}")
    return out


def _valid_pins(pins: Any) -> bool:
    return (
        isinstance(pins, dict)
        and set(pins) == set(_PIN_KEYS)
        and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in pins.values())
    )


def _until_problems(key: str, until: Any, basis: Any) -> list[str]:
    if basis in _NO_UNTIL_BASES:
        return [f"reasons {key!r}: until is refused for basis {basis}"]
    if not isinstance(until, dict) or len(until) != 1 or next(iter(until)) not in _UNTIL_KEYS:
        return [f"reasons {key!r}: until must be a one-key mapping of {list(_UNTIL_KEYS)}"]
    kind, value = next(iter(until.items()))
    if not isinstance(value, str) or not value:
        return [f"reasons {key!r}: until {kind} must be a non-empty string"]
    if kind == "rec" and not _REC_RE.match(value):
        return [f"reasons {key!r}: until rec {value!r} is not rec-N"]
    return []


def _reason_problems(key: str, entry: Any, bases: Any) -> list[str]:
    if not isinstance(entry, dict):
        return [f"reasons {key!r} must be a mapping"]
    if not {"basis", "why"} <= set(entry) or not set(entry) <= {"basis", "why", "until"}:
        return [f"reasons {key!r} must be exactly basis and why, plus optional until"]
    out: list[str] = []
    basis, why = entry["basis"], entry["why"]
    if not isinstance(basis, str) or (isinstance(bases, dict) and basis not in bases):
        out.append(f"reasons {key!r}: basis {basis!r} is not a reason_bases key")
    if not isinstance(why, str) or not 1 <= len(why) <= _WHY_MAX or "\n" in why:
        out.append(f"reasons {key!r}: why must be one line of 1 to {_WHY_MAX} characters")
    if "until" in entry:
        out += _until_problems(key, entry["until"], basis)
    return out


def _reasons_shape(data: dict[str, Any]) -> list[str]:
    out: list[str] = []
    bases, reasons = data.get("reason_bases"), data.get("reasons")
    if "reason_bases" in data and (
        not isinstance(bases, dict)
        or not bases
        or not all(isinstance(k, str) and isinstance(v, str) and v for k, v in bases.items())
    ):
        out.append("reason_bases must be a non-empty mapping of string keys to non-empty strings")
    if "reasons" in data:
        if not isinstance(reasons, dict) or not all(isinstance(k, str) for k in reasons):
            out.append("reasons must be a mapping with string keys")
        else:
            for key, entry in reasons.items():
                out += _reason_problems(key, entry, bases)
    return out


def _shape(table: Table) -> list[str]:
    data = table.data
    out = [f"missing key {k}" for k in TABLE_KEYS if k not in data]
    buckets = data.get("buckets")
    order = list(buckets) if isinstance(buckets, dict) else []
    if isinstance(buckets, dict):
        if set(buckets) != set(BUCKETS):
            out.append(f"buckets must be exactly {list(BUCKETS)}")
        for name, entry in buckets.items():
            if not isinstance(entry, dict) or set(entry) != {"ships", "meaning"}:
                out.append(f"bucket {name!r} must be exactly {{ships, meaning}}")
    elif "buckets" in data:
        out.append("buckets must be a mapping")
    exact = data.get("exact_only")
    if isinstance(exact, list):
        out += [f"exact_only lacks required {r}" for r in REQUIRED_EXACT_ONLY if r not in exact]
        out += [
            f"exact_only entry {e!r} must end in / and be absent from directories"
            for e in exact
            if not e.endswith("/") or e in table.directories
        ]
    out += [f"directory key {d!r} must end in /" for d in table.directories if not d.endswith("/")]
    out += [f"file key {f!r} must not end in /" for f in table.files if f.endswith("/")]
    for key, row in {**table.directories, **table.files}.items():
        out += _row_problems(key, row, order or list(BUCKETS))
    if "pins" in data and not _valid_pins(data["pins"]):
        out.append("pins must be exactly {split_max, candidate_max}, each an int (not a bool) of zero or more")
    return out + _reasons_shape(data)


def _overrides(table: Table) -> list[str]:
    # a split or candidate parent row never ships whole but is not repository_only, so it counts as a shipping default
    out = []
    for section in (table.directories, table.files):
        for key, row in section.items():
            if row.kind != "bucket" or row.bucket != "repository_only":
                continue
            parents = [d for d in table.directories if d != key and key.startswith(d)]
            inherited = table.directories[max(parents, key=len)] if parents else None
            if inherited is not None and (inherited.kind != "bucket" or inherited.bucket != "repository_only"):
                out.append(key)
    return sorted(out)


def _scan(path: Path, pattern: str, cache: dict[Path, str | None]) -> bool | None:
    if path not in cache:
        try:
            cache[path] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            cache[path] = None
    text = cache[path]
    return None if text is None else re.search(pattern, text, re.MULTILINE) is not None


def _until_findings(reasons: dict[str, Any], roadmaps: list[Path], audit: Path) -> list[str]:
    out = []
    cache: dict[Path, str | None] = {}
    for key, entry in reasons.items():
        until = entry.get("until")
        if until is None:
            continue
        kind, value = next(iter(until.items()))
        if kind == "tier_item":
            pattern, files = rf"^\s*- id: {re.escape(value)}\s*$", roadmaps
        elif kind == "audit_row":
            pattern, files = rf"^\s*{re.escape(value)}:", [audit]
        else:
            continue
        found = [_scan(f, pattern, cache) for f in files]
        if None in found:
            out.append(f"{key}: until {kind} {value} cannot be checked, a source file is unreadable")
        elif not any(found):
            out.append(f"{key}: until {kind} {value} names no such id")
    return out


def _reasons_leg(table: Table, roadmaps: list[Path], audit: Path) -> list[str]:
    name = "Release classification"
    reasons = table.data["reasons"]
    overrides = _overrides(table)
    out = []
    missing = [k for k in overrides if k not in reasons]
    if missing:
        fix = '<key>: {basis: <a reason_bases key>, why: "<one sentence>"} under reasons'
        out.append(f"{name}: reasons: no reason for {', '.join(missing)} (add {fix})")
    orphans = sorted(k for k in reasons if k not in overrides)
    if orphans:
        out.append(
            f"{name}: reasons: {', '.join(orphans)} names no repository_only override of a shipping default (remove it)"
        )
    unresolved = _until_findings(reasons, roadmaps, audit)
    if unresolved:
        out.append(f"{name}: reasons: until: {'; '.join(unresolved)}")
    return out


def _count(table: Table, kind: str) -> int:
    return sum(1 for r in [*table.directories.values(), *table.files.values()] if r.kind == kind)


def _stale(table: Table, pathset: set[str]) -> list[str]:
    out = [f for f in table.files if f not in pathset]
    out += [d for d in table.directories if not any(p.startswith(d) for p in pathset)]
    out += [d for d in table.directories if any(d.startswith(e) for e in table.exact_only)]
    return sorted(set(out))


def _redundant(table: Table) -> list[str]:
    out = [f for f, r in table.files.items() if not any(f.startswith(e) for e in table.exact_only) and table.inherited(f) == r]
    for d, row in table.directories.items():
        parents = [k for k in table.directories if k != d and d.startswith(k)]
        if parents and table.directories[max(parents, key=len)] == row:
            out.append(d)
    return sorted(set(out))


def _base_table(base_text: str | None) -> tuple[Table | None, str]:
    text = base_text
    if text is None:
        base = _common.status_diff_base()
        if base is None:
            return None, "no diff base"
        result = _common.run(
            ["git", "show", f"{base}:{release_table.CONTRACT_REL}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=_common.ROOT,
        )
        if result.returncode != 0:
            return None, "contract absent at base"
        text = result.stdout
    try:
        table = release_table.loads(text, "base contract")
    except (ValueError, yaml.YAMLError):
        return None, "base contract fails to load"
    if not _valid_pins(table.data.get("pins")):
        return None, "base contract holds no valid pins"
    return table, ""


def _pin_raises(table: Table, base: Table) -> list[str]:
    base_rows = {**base.directories, **base.files}
    owners = {k: {r.rec for r in base_rows.values() if r.kind == k} for k in ("split", "candidate")}
    out = []
    for key, row in {**table.directories, **table.files}.items():
        if row.kind in owners and base_rows.get(key) != row and row.rec not in owners[row.kind]:
            out.append(f"{key} ({row.kind} naming {row.rec})")
    return sorted(out)


@registry.register("validate_release_classification")
def validate_release_classification(
    failed: list[str],
    contract_path: Path | None = None,
    paths: list[str] | None = None,
    base_text: str | None = None,
    roadmap_paths: list[Path] | None = None,
    audit_path: Path | None = None,
) -> None:
    print("\n=== Release classification table (rec-5563) ===")
    name = "Release classification"
    try:
        table = release_table.load(contract_path)
        listed = list(paths) if paths is not None else release_table.tracked_paths()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        failed.append(f"{name}: cannot load {release_table.CONTRACT_REL}: {exc}")
        return
    problems = _shape(table)
    if problems:
        failed.append(f"{name}: shape: " + "; ".join(problems) + f" (fix {release_table.CONTRACT_REL})")
        registry.failure_detail([release_table.CONTRACT_REL])
        return
    detail: list[str] = []
    for leg, keys, fix in (
        (
            "sorted",
            [
                n
                for n, m in (("directories", table.directories), ("files", table.files), ("reasons", table.data["reasons"]))
                if list(m) != sorted(m)
            ],
            "sort the keys ascending",
        ),
        ("stale", _stale(table, set(listed)), "remove the row"),
        ("redundant", _redundant(table), "remove the row; it equals the inherited directory row"),
    ):
        if keys:
            failed.append(f"{name}: {leg}: {', '.join(keys)} ({fix})")
            detail += keys
    unresolved = [p for p in listed if table.resolve(p) is None]
    if unresolved:
        failed.append(
            f"{name}: unclassified path(s): {', '.join(unresolved)} (add a files row, or a directories default; a path under "
            "an exact_only directory needs its own files row; a stray untracked local file can be the cause)"
        )
        detail += unresolved
    for kind, pin in (("split", "split_max"), ("candidate", "candidate_max")):
        if table.data["pins"][pin] != _count(table, kind):
            failed.append(
                f"{name}: pins.{pin} is {table.data['pins'][pin]} but the table holds {_count(table, kind)} {kind} rows"
            )
            detail.append(f"pins.{pin}")
    roadmaps = roadmap_paths if roadmap_paths is not None else [_common.ROOT / r for r in ROADMAP_RELS]
    for finding in _reasons_leg(table, roadmaps, audit_path if audit_path is not None else _common.ROOT / AUDIT_REL):
        failed.append(finding)
        detail.append("reasons")
    base, why = _base_table(base_text)
    if base is None:
        print(f"  NOTE: pin-raise half skipped ({why})")
    else:
        raised = _pin_raises(table, base)
        if raised:
            failed.append(
                f"{name}: new or changed split or candidate row(s) must name a rec that already owns a same-kind row at the "
                f"base: {', '.join(raised)} (join an existing rec, e.g. rec-5589 or rec-5591)"
            )
            detail += raised
    if detail:
        registry.failure_detail(detail)
    registry.examined(len(listed), unit="paths")
