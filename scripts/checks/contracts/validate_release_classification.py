"""Completeness and shape gate for docs/contracts/release-classification.yaml (rec-5563).

Legs: (1) shape, (2) sorted, (3) completeness (every tracked or new untracked path resolves), (4) stale rows,
(5) redundant rows, (6) pins equal the split and candidate row counts, and a pin rises against the base only when a
new or changed split or candidate row names a rec that already owns a same-kind row there. The import, path-read and
wheel-contents legs are later recs (rec-5814, rec-5573, rec-5593). Never raises.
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
TABLE_KEYS = ("buckets", "row_grammar", "exact_only", "pins", "directories", "files")
_REC_RE = re.compile(r"^rec-[0-9]+$")
_PIN_KEYS = {"split_max": "split", "candidate_max": "candidate"}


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
    failed: list[str], contract_path: Path | None = None, paths: list[str] | None = None, base_text: str | None = None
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
            [n for n, m in (("directories", table.directories), ("files", table.files)) if list(m) != sorted(m)],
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
