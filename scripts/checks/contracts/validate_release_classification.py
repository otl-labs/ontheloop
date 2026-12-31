"""Completeness and shape gate for docs/contracts/release-classification.yaml (rec-5563) and its rows file (rec-6719).

Legs: (1) shape, (2) sorted, (3) completeness (every tracked or new untracked path resolves), (4) stale rows,
(5) redundant rows, (6) pins equal the split and candidate row counts, and a pin rises against the base only when a
new or changed split or candidate row names a rec that already owns a same-kind row there, and (7) reasons: every
repository_only row that overrides a shipping directory default carries one checked reason on the row (rec-6020), and (8)
destinations: every tracked config/ file has exactly one home in the destinations ledger, whose home names are read
from destinations.homes, and a setting's current_home under config/ sits in a home that holds settings (rec-6108), and (9)
ships: every contract, skill and command whose row is release_schema_defaults ships nothing that names this repository's own,
and (10) demoted: a base row of any other kind (a shipping bucket, a split or a candidate) does not leave a path to
repository_only unless a new amendment_log row names that base row and the rec, plan or Decision behind it (rec-6029). Leg 10
does not see a file that moves to another folder or a path that falls under an override row that states its reason, and it does
not look the pointer up. (11) logged: a change to the rows file adds an amendment_log row to the contract. Legs 10 and 11 need
the diff base.
The import leg is release_import_boundary.py; the wheel-contents leg is a later rec (rec-5593); the path-read leg is
validate_file_location_roots' repository-path counter (scripts/checks/hygiene/_repo_paths.py), not this check. Against
the diff base, the count of destinations entries outside `stays` never rises (rec-6331). Never raises.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import _amendment_retention, release_table
from scripts.checks.contracts.release_table import REASONED, Row, Table
from scripts.paths import PathRoleError, role
from scripts.release import shipped_contract, shipped_prose
from scripts.settings import SettingsError
from scripts.settings.current_homes import ROLE as CURRENT_HOMES_ROLE
from scripts.settings.current_homes import read_current_homes

BUCKETS = ("core_engine", "release_schema_defaults", "init_scaffold", "optional_profile", "repository_only")
REQUIRED_EXACT_ONLY = (".claude/commands/", ".claude/skills/", "docs/contracts/")
TABLE_KEYS = (
    "buckets",
    "row_grammar",
    "exact_only",
    "pins",
    "reason_bases",
    "directories",
    "files",
    "destinations",
)
_REC_RE = re.compile(r"^rec-[0-9]+$")
_PIN_KEYS = {"split_max": "split", "candidate_max": "candidate"}
_UNTIL_KEYS = ("rec", "tier_item", "audit_row")
_NO_UNTIL_BASES = ("one_off", "repository_instance_data")
_WHY_MAX = 120
REASON_FORM = '<path>: {repository_only: <a reason_bases key>, why: "<one sentence>"}'
ROADMAP_RELS = ("docs/ROADMAP-PLATFORM.yaml", "docs/ROADMAP-PLATFORM-ARCHIVE.yaml")
AUDIT_REL = "audits/release-boundary-79f93f087.yaml"
STAYS_HOME = "stays"
COUNT_FIX = (
    "a new file, or the extra part of a split, takes its Decision 301 cl.1 home outside config/ in the same change; "
    f"only this repository's own deployment and development files join config/, under {STAYS_HOME}"
)
DEMOTED_FIX = (
    "give the paths a row, or add an amendment_log row whose summary holds the old row's key and the rec, plan or Decision "
    "that settles it"
)
LOGGED_FIX = f"add a terse amendment_log row to {release_table.CONTRACT_REL} naming the plan or rec"
DEST_FIX = "add it under one home in release-classification.yaml destinations.paths, Decision 301 cl.2"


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
        return [f"reason on {key!r}: until is refused for basis {basis}"]
    if not isinstance(until, dict) or len(until) != 1 or next(iter(until)) not in _UNTIL_KEYS:
        return [f"reason on {key!r}: until must be a one-key mapping of {list(_UNTIL_KEYS)}"]
    kind, value = next(iter(until.items()))
    if not isinstance(value, str) or not value:
        return [f"reason on {key!r}: until {kind} must be a non-empty string"]
    if kind == "rec" and not _REC_RE.match(value):
        return [f"reason on {key!r}: until rec {value!r} is not rec-N"]
    return []


def _reason_problems(key: str, entry: dict[Any, Any], bases: Any) -> list[str]:
    if not {REASONED, "why"} <= set(entry) or not set(entry) <= {REASONED, "why", "until"}:
        return [f"reason on {key!r} must be exactly repository_only and why, plus optional until"]
    out: list[str] = []
    basis, why = entry[REASONED], entry["why"]
    if not isinstance(basis, str) or (isinstance(bases, dict) and basis not in bases):
        out.append(f"reason on {key!r}: basis {basis!r} is not a reason_bases key")
    if not isinstance(why, str) or not 1 <= len(why) <= _WHY_MAX or "\n" in why:
        out.append(f"reason on {key!r}: why must be one line of 1 to {_WHY_MAX} characters")
    if "until" in entry:
        out += _until_problems(key, entry["until"], basis)
    return out


def _reasoned(table: Table) -> dict[str, dict[str, Any]]:
    return {k: r.reason for k, r in {**table.directories, **table.files}.items() if r.reason is not None}


def _reasons_shape(table: Table) -> list[str]:
    out: list[str] = []
    data = table.data
    bases = data.get("reason_bases")
    if "reason_bases" in data and (
        not isinstance(bases, dict)
        or not bases
        or not all(isinstance(k, str) and isinstance(v, str) and v for k, v in bases.items())
    ):
        out.append("reason_bases must be a non-empty mapping of string keys to non-empty strings")
    if "reasons" in data:
        out.append(f"top-level reasons is retired; write each reason on its row, {REASON_FORM}")
    for key, entry in _reasoned(table).items():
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
    return out + _reasons_shape(table)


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
    reasons = _reasoned(table)
    overrides = _overrides(table)
    out = []
    missing = [k for k in overrides if k not in reasons]
    if missing:
        out.append(f"{name}: reasons: no reason for {', '.join(missing)} (write the row as {REASON_FORM})")
    orphans = sorted(k for k in reasons if k not in overrides)
    if orphans:
        out.append(
            f"{name}: reasons: {', '.join(orphans)} carries a reason but is no repository_only override of a shipping "
            "default (write the bare bucket name)"
        )
    unresolved = _until_findings(reasons, roadmaps, audit)
    if unresolved:
        out.append(f"{name}: reasons: until: {'; '.join(unresolved)}")
    return out


def _dest_homes(homes: Any) -> tuple[dict[str, bool], list[str]]:
    if not isinstance(homes, dict) or not homes:
        return {}, ["destinations.homes must be a non-empty mapping"]
    out: dict[str, bool] = {}
    problems: list[str] = []
    for name, entry in homes.items():
        ok = isinstance(entry, dict) and set(entry) == {"to", "holds_settings"}
        ok = ok and isinstance(entry["to"], str) and bool(entry["to"]) and isinstance(entry["holds_settings"], bool)
        if not isinstance(name, str) or not ok:
            problems.append(f"destinations.homes {name!r} must be {{to: non-empty string, holds_settings: bool}}")
        else:
            out[name] = entry["holds_settings"]
    return out, problems


def _dest_entry_problems(home: str, entries: Any) -> list[str]:
    if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
        return [f"destinations.paths.{home} must be a list of strings"]
    out = [
        f"destinations.paths.{home}: {e!r} must be under config/ and name more than config/"
        for e in entries
        if not e.startswith("config/") or e == "config/"
    ]
    if entries != sorted(set(entries)):
        out.append(f"destinations.paths.{home} must be sorted and free of duplicates")
    dirs = [e for e in entries if e.endswith("/")]
    nested = [e for e in entries if any(e != d and e.startswith(d) for d in dirs)]
    if nested:
        out.append(f"destinations.paths.{home}: {', '.join(nested)} nested under another entry of the same home (remove)")
    return out


def _dest_current_homes(path: Path | None) -> tuple[list[Any], str]:
    try:
        homes = read_current_homes(path if path is not None else role(CURRENT_HOMES_ROLE))
    except (SettingsError, PathRoleError) as exc:
        return [], f"cannot read the current homes: {exc}"
    return [entry.get("current_home") for entry in homes.values() if entry is not None], ""


def _dest_owners(settings_home: dict[str, bool], paths: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    out = [f"destinations.paths names home {h!r} that destinations.homes does not" for h in paths if h not in settings_home]
    owner: dict[str, str] = {}
    for home, entries in paths.items():
        problems = _dest_entry_problems(home, entries)
        out += problems
        if isinstance(entries, list) and not problems:
            for e in entries:
                if e in owner and owner[e] != home:
                    out.append(f"{e} is listed under both {owner[e]} and {home} (one home only)")
                owner.setdefault(e, home)
    return owner, out


def _dest_current_problems(
    currents: list[Any], ledger: Table, settings_home: dict[str, bool], tracked: list[str]
) -> list[str]:
    out: list[str] = []
    for cur in currents:
        if cur is None or (isinstance(cur, str) and not cur.startswith("config/")):
            continue
        row = ledger.resolve(cur) if isinstance(cur, str) else None
        if row is None or not any(p == cur or (cur.endswith("/") and p.startswith(cur)) for p in tracked):
            out.append(f"current_home {cur!r} matches no tracked config/ file with a home")
        elif not settings_home[row.bucket or ""]:
            out.append(f"current_home {cur} sits in home {row.bucket}, which holds no settings (Decision 224 cl.6)")
    return out


def _destinations_leg(table: Table, listed: list[str], homes_path: Path | None) -> list[str]:
    dest = table.data.get("destinations")
    if not isinstance(dest, dict) or set(dest) != {"homes", "paths"} or not isinstance(dest["paths"], dict):
        return ["destinations must be exactly {homes, paths}, paths a mapping"]
    settings_home, out = _dest_homes(dest["homes"])
    paths: dict[str, Any] = dest["paths"]
    owner, more = _dest_owners(settings_home, paths)
    if out or more:
        return out + more
    files = {e: Row("bucket", bucket=h) for h, es in paths.items() for e in es if not e.endswith("/")}
    dirs = {e: Row("bucket", bucket=h) for h, es in paths.items() for e in es if e.endswith("/")}
    ledger = Table(table.data, dirs, files, ())
    tracked = [p for p in listed if p.startswith("config/")]
    missing = [p for p in tracked if ledger.resolve(p) is None]
    if missing:
        out.append(f"config/ file(s) without a home: {', '.join(missing)} ({DEST_FIX})")
    stale = [e for e in owner if not any(p == e or (e.endswith("/") and p.startswith(e)) for p in tracked)]
    if stale:
        out.append(f"destinations entries matching no tracked file: {', '.join(sorted(stale))} (remove them)")
    currents, why = _dest_current_homes(homes_path)
    if why:
        return [*out, why]
    return out + _dest_current_problems(currents, ledger, settings_home, tracked)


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


def _show(base: str, rel: str) -> str | None:
    result = _common.run(["git", "show", f"{base}:{rel}"], capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT)
    return result.stdout if result.returncode == 0 else None


def _base_table(base_text: str | None) -> tuple[Table | None, str]:
    text, rows = base_text, None
    if text is None:
        base = _common.status_diff_base()
        if base is None:
            return None, "no diff base"
        shown = _show(base, release_table.CONTRACT_REL)
        if shown is None:
            return None, "contract absent at base"
        text, rows = shown, _show(base, release_table.ROWS_REL)
    try:
        table = release_table.loads(text, "base contract", rows)
    except (ValueError, yaml.YAMLError):
        return None, "base contract fails to load"
    if not _valid_pins(table.data.get("pins")):
        return None, "base contract holds no valid pins"
    return table, ""


def _ledger_sets(data: dict[str, Any]) -> tuple[set[str], set[str]] | None:
    dest = data.get("destinations")
    paths = dest.get("paths") if isinstance(dest, dict) else None
    if not isinstance(paths, dict):
        return None
    if not all(isinstance(es, list) and all(isinstance(e, str) for e in es) for es in paths.values()):
        return None
    outside = {e for h, es in paths.items() if h != STAYS_HOME for e in es}
    return outside, set(paths.get(STAYS_HOME, []))


def _count_rise(table: Table, base: Table) -> str:
    """Destinations count leg: entries outside the `stays` home never rise against the base (Decision 301 cl.2)."""
    head, before = _ledger_sets(table.data), _ledger_sets(base.data)
    homes = table.data.get("destinations", {}).get("homes") if isinstance(table.data.get("destinations"), dict) else None
    if head is None or before is None or not isinstance(homes, dict):
        return ""
    if STAYS_HOME not in homes and head[0]:
        return f"destinations.homes has no {STAYS_HOME!r} home, so entries outside it cannot be counted"
    now, was = len(head[0] - before[1]), len(before[0])
    if now <= was:
        return ""
    return f"destinations: entries outside {STAYS_HOME!r} rose from {was} at the base to {now} ({COUNT_FIX})"


def _pin_raises(table: Table, base: Table) -> list[str]:
    base_rows = {**base.directories, **base.files}
    owners = {k: {r.rec for r in base_rows.values() if r.kind == k} for k in ("split", "candidate")}
    out = []
    for key, row in {**table.directories, **table.files}.items():
        if row.kind in owners and base_rows.get(key) != row and row.rec not in owners[row.kind]:
            out.append(f"{key} ({row.kind} naming {row.rec})")
    return sorted(out)


def _row_key(table: Table, path: str) -> str:
    return path if path in table.files else max((d for d in table.directories if path.startswith(d)), key=len, default="")


def _ruled(key: str, rows: list[Any]) -> bool:
    named = re.compile(rf"(?<![\w./-]){re.escape(key)}(?![\w/-]|\.\w)")
    for row in rows:
        anchored = any(t.startswith(("PLAN-", "rec-", "Decision ")) for t in _amendment_retention.row_pointers(row))
        if anchored and isinstance(row, dict) and named.search(str(row.get("summary"))):
            return True
    return False


def _fresh_log_rows(table: Table, base: Table) -> list[Any]:
    logs = [t.data.get("amendment_log") for t in (base, table)]
    old, new = (log if isinstance(log, list) else [] for log in logs)
    return [new[i] for i in _amendment_retention.pair_rows(old, new, {})[2]]


def _unlogged(table: Table, base: Table) -> list[str]:
    """Tables of the rows file that differ from the base with no new amendment_log row. A table that still holds its rows needs
    no such leg: validate_contract_drift asks for the log row there, and it reads the contract alone."""
    if not table.rows_apart:
        return []
    changed = [k for k in release_table.ROW_KEYS if table.data.get(k) != base.data.get(k)]
    return changed if changed and not _fresh_log_rows(table, base) else []


def _demoted(table: Table, base: Table, listed: list[str]) -> list[str]:
    """Base rows with a path that now falls to a bare repository_only row and that no new amendment_log row names."""
    overrides = set(_overrides(table))
    fallen: dict[str, list[str]] = {}
    for path in listed:
        was, now = base.resolve(path), table.resolve(path)
        if was is None or was.bucket == REASONED:
            continue
        # an override row answers to the reasons leg, which asks for the reason on the row itself
        if now is None or now.bucket != REASONED or _row_key(table, path) in overrides:
            continue
        fallen.setdefault(_row_key(base, path), []).append(path)
    fresh = _fresh_log_rows(table, base) if fallen else []
    return [f"{k} ({len(ps)} path(s), such as {ps[0]})" for k, ps in sorted(fallen.items()) if not _ruled(k, fresh)]


@registry.register("validate_release_classification")
def validate_release_classification(
    failed: list[str],
    contract_path: Path | None = None,
    paths: list[str] | None = None,
    base_text: str | None = None,
    roadmap_paths: list[Path] | None = None,
    audit_path: Path | None = None,
    current_homes_path: Path | None = None,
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
        where = f"{release_table.CONTRACT_REL} or {release_table.ROWS_REL}"
        failed.append(f"{name}: shape: " + "; ".join(problems) + f" (fix {where})")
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
    roadmaps = roadmap_paths if roadmap_paths is not None else [_common.ROOT / r for r in ROADMAP_RELS]
    for finding in _reasons_leg(table, roadmaps, audit_path if audit_path is not None else _common.ROOT / AUDIT_REL):
        failed.append(finding)
        detail.append("reasons")
    for finding in _destinations_leg(table, listed, current_homes_path):
        failed.append(f"{name}: destinations: {finding}")
        detail.append("destinations")
    for finding in [*shipped_contract.unshippable(table, listed), *shipped_prose.unshippable_prose(table, listed)]:
        failed.append(f"{name}: ships: {finding} (say it for any deployment, or move it to a comment beside the key)")
        detail.append("ships")
    base, why = _base_table(base_text)
    if base is None:
        print(f"  NOTE: pin-raise half, destinations count leg and the logged and demoted legs skipped ({why})")
    else:
        rise = _count_rise(table, base)
        if rise:
            failed.append(f"{name}: {rise}")
            detail.append("destinations")
        raised = _pin_raises(table, base)
        if raised:
            failed.append(
                f"{name}: new or changed split or candidate row(s) must name a rec that already owns a same-kind row at the "
                f"base: {', '.join(raised)} (join an existing rec, e.g. rec-5589 or rec-5591)"
            )
            detail += raised
        unlogged = _unlogged(table, base)
        if unlogged:
            failed.append(f"{name}: logged: {', '.join(unlogged)} changed with no new amendment_log row ({LOGGED_FIX})")
            detail.append("logged")
        demoted = _demoted(table, base, listed)
        if demoted:
            failed.append(
                f"{name}: demoted: row(s) whose paths now fall to repository_only: {', '.join(demoted)} ({DEMOTED_FIX})"
            )
            detail.append("demoted")
    if detail:
        registry.failure_detail(detail)
    registry.examined(len(listed), unit="paths")
