"""Source-registry CI guard: the complete producer-module scan set's
hardcoded source string literals (Decision 104, extended by Decision 124, widened by
PLAN-convergence-health-prod-drift-red / Decision 170)."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any, Iterator

from scripts.checks import _common, registry
from scripts.checks.contracts import release_table
from scripts.ops_portal import source_registry
from scripts.paths import contract_rel, role_rel
from scripts.personas import persona_index

_LIVE_ID = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")

# The COMPLETE scan set (constraints: exactly this list, never scripts/** wholesale -- src/ and
# tests/ carry unrelated "source": "..." keys (layer, mock, custom-source) that would
# red collaterally). Repo-relative STRINGS, joined against _common.ROOT at CALL TIME inside
# _resolve_scanned_paths -- never resolved at import time: tests/checks/_common/test_primitives.py
# patches scripts.checks._common.ROOT and dispatches this check, and an import-time absolute
# constant would freeze the real ROOT and silently defeat that seam. A "*.py" entry is a glob
# pattern, expanded at call time (the ops_portal implementation package, Decision 124, holds more
# than one file).
SCANNED_PATHS: tuple[str, ...] = (
    "scripts/ops_data_portal.py",
    "scripts/ops_portal/*.py",
    "scripts/convergence_health/code_drift.py",
    "scripts/convergence_health/column_drift.py",
    "scripts/convergence_health/escalate.py",
    "scripts/convergence_health/sensor_liveness.py",
    "scripts/checks/_budget_recs.py",
    "scripts/ci_rca/probe_health.py",
    "scripts/preflight/ci_rca_gauges.py",
    "scripts/ducklake_smoke/lambda_ops_gates.py",
    "scripts/backlog_health/escalate.py",
    "scripts/telemetry_verify/alarms.py",
    "scripts/ci/actions_capacity_alarm.py",
    "scripts/ci/batch_alarm.py",
    "scripts/ci/telemetry_alarm_recs.py",
    "scripts/convergence_health/dispatch_integrity.py",
    "scripts/preflight/reversal_reviews.py",
    "scripts/checks/decisions/append_only_census_recs.py",
    "scripts/feedback_loop/proposals.py",
    "scripts/checks/hygiene/derived_list_recs.py",
)


def _resolve_scanned_paths(root: Path) -> list[Path]:
    """Expand SCANNED_PATHS against `root`, globbing any entry that carries a `*`."""
    resolved: list[Path] = []
    for entry in SCANNED_PATHS:
        if "*" in entry:
            resolved.extend(sorted(root.glob(entry)))
        else:
            resolved.append(root / entry)
    return resolved


def _entry_findings(parts: dict[str, list[Any]]) -> list[str]:
    """One string per malformed, duplicate, misspelt or badly joined registry entry, over both parts as one list."""
    live, _ = source_registry.registry_ids([entry for entries in parts.values() for entry in entries])
    findings: list[str] = []
    seen: set[str] = set()
    for where, index, entry in ((rel, i, e) for rel, entries in parts.items() for i, e in enumerate(entries)):
        if not isinstance(entry, dict):
            findings.append(f"{where} entries[{index}] is not a mapping")
            continue
        cid = entry.get("canonical_id")
        if not isinstance(cid, str) or not cid:
            findings.append(f"{where} entries[{index}] has no non-empty string canonical_id")
            continue
        if cid in seen:
            findings.append(f"{where} canonical_id '{cid}' is registered more than once")
        seen.add(cid)
        if "status" in entry and entry["status"] != "legacy":
            findings.append(f"{where} '{cid}' status is {entry['status']!r}; the only value is 'legacy'")
        legacy = entry.get("status") == "legacy"
        if not legacy and not _LIVE_ID.fullmatch(cid):
            findings.append(f"{where} live id '{cid}' is not lower case letters and digits joined by single '-' or '_'")
        if "joins_to" in entry:
            target = entry["joins_to"]
            if not legacy:
                findings.append(f"{where} '{cid}' has joins_to without status legacy")
            if not isinstance(target, str) or target not in live:
                findings.append(f"{where} '{cid}' joins_to {target!r} is not a live id")
    return findings


def _monitor_closes_findings(entries: list[dict[str, Any]]) -> list[str]:
    """One string per monitor_closes value that is no non-empty list, repeated item, or item that names no single probe."""
    from scripts.ops_portal.registered_probes import monitor_closes_prefix, registered_probe_error  # noqa: PLC0415

    findings: list[str] = []
    for entry in entries:
        if "monitor_closes" not in entry:
            continue
        cid, items = str(entry.get("canonical_id")), entry["monitor_closes"]
        if not isinstance(items, list) or not items:
            findings.append(f"{cid} monitor_closes: value is not a non-empty list")
            continue
        listed = entry.get("acceptance_probes")
        probes = [p for p in listed if registered_probe_error(p) is None] if isinstance(listed, list) else []
        for index, item in enumerate(items):
            if item in items[:index]:
                findings.append(f"{cid} monitor_closes: repeats item {item!r}")
            try:
                monitor_closes_prefix(probes, cid, item)
            except ValueError as exc:
                findings.append(f"{cid} monitor_closes: {exc}")
    return findings


def _release_rows(root: Path) -> release_table.Table | None:
    """The release classification, or None when the file is absent (left to validate_release_classification)."""
    path = root / release_table.CONTRACT_REL
    return release_table.load(path) if path.exists() else None


def _ships(rows: release_table.Table, rel: str, *, whole: bool = False) -> bool:
    """True when the file ships: a shipping bucket or, unless `whole`, a split row, one half of which ships."""
    row = rows.resolve(rel)
    if row is None or row.kind == "candidate":
        return False
    return not whole if row.kind == "split" else row.bucket != release_table.REASONED


def _names(text: str, cid: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(cid)}(?![\w-])", text) is not None


def _partition_findings(root: Path, rows: release_table.Table | None, shipped: list[Any], instance: list[Any]) -> list[str]:
    """Hold each row in its part: a shipped row is live and names, in shipped_by, a shipping file that names its id."""
    shipped_rel, instance_rel = source_registry.part_rels()
    findings = [
        f"{instance_rel} '{e.get('canonical_id')}' has shipped_by; a row that shipped code names belongs in {shipped_rel}"
        for e in instance
        if isinstance(e, dict) and "shipped_by" in e
    ]
    for entry in (e for e in shipped if isinstance(e, dict)):
        cid, where = entry.get("canonical_id"), entry.get("shipped_by")
        problem = None
        if entry.get("status") == "legacy":
            problem = "is legacy"
        elif not isinstance(where, str) or not (root / where).is_file():
            problem = f"shipped_by {where!r} is not a file"
        elif where != posixpath.normpath(where):
            problem = f"shipped_by {where} is not a plain repository path"
        elif where in source_registry.part_rels():
            problem = f"shipped_by {where} is the registry itself"
        elif rows is not None and not _ships(rows, where):
            problem = f"shipped_by {where} does not ship"
        elif isinstance(cid, str) and not _names((root / where).read_text(encoding="utf-8"), cid):
            problem = f"shipped_by {where} does not name the id"
        if problem:
            findings.append(f"{shipped_rel} '{cid}' {problem}; a row no shipped file names belongs in {instance_rel}")
    return findings


def _persona_part_findings(root: Path, rows: release_table.Table | None, shipped: list[Any], instance: list[Any]) -> list[str]:
    """Hold a persona's registry_key in the part its own contract decides.

    executor-personas.yaml names every persona, so standing there is no proof that an adopter gets the id: the persona's
    contract is. _reference_findings reports an index that cannot be read.
    """
    index = contract_rel("executor-personas.yaml")
    try:
        personas = persona_index.load(root)["personas"]
        named = [(row["registry_key"], row.get("contract")) for row in personas if "registry_key" in row]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    own = {e.get("canonical_id") for e in instance if isinstance(e, dict)}
    by_index = {e.get("canonical_id") for e in shipped if isinstance(e, dict) and e.get("shipped_by") == index}
    shipped_rel, instance_rel = source_registry.part_rels()
    findings = []
    if rows is None:
        return []
    for cid, contract in named:
        ships = isinstance(contract, str) and _ships(rows, contract)
        if ships and cid in own:
            findings.append(
                f"{instance_rel} '{cid}' is a persona whose contract {contract} ships; its row belongs in {shipped_rel}"
            )
        elif not ships and cid in by_index:
            findings.append(
                f"{shipped_rel} '{cid}' is a persona whose contract {contract} does not ship; it belongs in {instance_rel}"
            )
    return findings


def _persona_row_findings(root: Path, rows: release_table.Table | None) -> list[str]:
    """Hold each personas row in the part of the index that its contract's release class decides."""
    try:
        parts = persona_index.load_parts(root)
        persona_index.join(*parts)
    except (OSError, ValueError):
        return []  # _reference_findings reports an index that cannot be read, and one with a single part has no choice
    if rows is None:
        return []
    findings = []
    for ships, part, rel, other in zip((True, False), parts, persona_index.rels(), reversed(persona_index.rels())):
        for row in part["personas"]:
            if _ships(rows, str(row.get("contract"))) is not ships:
                does = "does not ship" if ships else "ships"
                findings.append(f"{rel} persona '{row.get('persona')}': its contract {does}, so its row belongs in {other}")
    return findings


def _persona_references(data: Any) -> Iterator[str]:
    """executor-personas.yaml: every personas[].registry_key."""
    rows = data["personas"]
    if not isinstance(rows, list):
        raise TypeError("personas is not a list")
    for row in rows:
        if "registry_key" in row.keys():
            yield row["registry_key"]


def _surface_references(data: Any) -> Iterator[str]:
    """The agent surface list (path role agents): every surfaces[].agent."""
    surfaces = data["surfaces"]
    if not isinstance(surfaces, list):
        raise TypeError("surfaces is not a list")
    for row in surfaces:
        if "agent" in row.keys():
            yield row["agent"]


def _priority_references(data: Any) -> Iterator[str]:
    """ops_recommendations.yaml: every source_priority_map key."""
    yield from data["fields"]["priority"]["derivation"]["source_priority_map"].keys()


def _reference_findings(root: Path, live: set[str], legacy: dict[str, str | None]) -> tuple[list[str], dict[str, int]]:
    """Check the lists that name agents. Returns the findings and the references read per file.

    An absent file is left to the check that owns it. A legacy id is refused, except as a source_priority_map key,
    which scores stored rows and only has to be registered.
    """
    lists = (
        (contract_rel("executor-personas.yaml"), "registry_key", _persona_references, False),
        (role_rel("agents"), "agent", _surface_references, False),
        (contract_rel("ops_recommendations.yaml"), "source_priority_map key", _priority_references, True),
    )
    import yaml  # noqa: PLC0415

    findings: list[str] = []
    counts: dict[str, int] = {}
    for rel, what, read, stored_rows in lists:
        path = root / rel
        if not path.exists():
            continue
        try:
            data = (
                persona_index.load(root) if read is _persona_references else yaml.safe_load(path.read_text(encoding="utf-8"))
            )
            names = list(read(data))
            if not all(isinstance(name, str) for name in names):
                raise TypeError(f"a {what} is not a string")
        except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
            findings.append(f"{rel} could not be read for its {what} references: {type(exc).__name__}: {exc}")
            continue
        counts[rel] = len(names)
        for name in names:
            if stored_rows:
                if name not in live and name not in legacy:
                    findings.append(f"{rel} {what} '{name}' is not a registered id")
            elif name in legacy:
                findings.append(f"{rel} {what} '{name}' is a legacy id{_use_instead(legacy[name])}")
    return findings, counts


def _use_instead(joins_to: str | None) -> str:
    return f"; use '{joins_to}'" if joins_to else ""


@registry.register("check_source_registry", owner="platform")
def check_source_registry(failed: list[str]) -> None:
    """Scan every module in SCANNED_PATHS (the portal surface plus the enumerated producer
    modules that file/close recs -- see that constant's docstring) for hardcoded source string
    literals and verifies each is registered. Wired into run_python_checks() -- runs on presubmit
    (pre=True, pre_globs=None -- ungated, so no scanned path can skip the fast tier regardless of
    which file a PR touches).

    Also checks the registry's own entries (_entry_findings), which part each row stands in (_partition_findings) and the
    lists that name agents (_reference_findings). examined() counts source literals only, not entries or references.
    """
    print("\n=== Source registry CI guard ===")

    try:
        shipped, instance = source_registry.load_parts(*source_registry.part_paths(_common.ROOT))
        rows = _release_rows(_common.ROOT)
    except ValueError as exc:
        print(f"  FAIL: {exc}")
        failed.append("Source registry CI guard")
        registry.skipped("the source registry or the release classification is unreadable")
        return

    violations = _entry_findings(dict(zip(source_registry.part_rels(), (shipped, instance))))
    violations += _partition_findings(_common.ROOT, rows, shipped, instance)
    entries = [e for e in (*shipped, *instance) if isinstance(e, dict)]
    violations += _persona_part_findings(_common.ROOT, rows, shipped, instance)
    violations += _persona_row_findings(_common.ROOT, rows)
    live, legacy = source_registry.registry_ids(entries)
    shipped_ids = {e.get("canonical_id") for e in shipped if isinstance(e, dict)}
    valid_ids = live | legacy.keys()
    reference_violations, reference_counts = _reference_findings(_common.ROOT, live, legacy)
    violations += reference_violations

    scanned_files = [p for p in _resolve_scanned_paths(_common.ROOT) if p.exists()]

    literal_count = 0
    for scanned_path in scanned_files:
        scanned_source = scanned_path.read_text(encoding="utf-8")
        rel_label = scanned_path.relative_to(_common.ROOT).as_posix()

        for match in re.finditer(r'source\s*==\s*[\'"]([^\'"]+)[\'"]|"source"\s*:\s*"([^"]+)"', scanned_source):
            literal = match.group(1) or match.group(2)
            if not literal or literal.startswith("{"):
                continue
            literal_count += 1
            if literal not in valid_ids:
                violations.append(f"{rel_label} hardcoded source '{literal}' is not a registered id")
            elif literal in legacy:
                violations.append(f"{rel_label} hardcoded source '{literal}' is a legacy id{_use_instead(legacy[literal])}")
            elif literal not in shipped_ids and rows is not None and _ships(rows, rel_label, whole=True):
                shipped_rel = source_registry.part_rels()[0]
                violations.append(f"{rel_label} ships and names source '{literal}'; its row belongs in {shipped_rel}")

    registry.examined(literal_count, unit="source_literals")

    from scripts.ops_portal.acceptance_lint import probe_assert_tokens, registered_probe_error

    probe_count = 0
    for entry in entries:
        if "acceptance_probes" not in entry:
            continue
        probes = entry["acceptance_probes"]
        cid = entry.get("canonical_id")
        if not isinstance(probes, list):
            violations.append(f"{cid} acceptance_probes[-]: value is not a list")
            continue
        seen_tokens: set[str] = set()
        for index, probe in enumerate(probes):
            probe_count += 1
            reason = registered_probe_error(probe)
            if reason:
                violations.append(f"{cid} acceptance_probes[{index}]: {reason}")
                continue
            for token in sorted(probe_assert_tokens(probe) & seen_tokens):
                violations.append(f"{cid} acceptance_probes[{index}]: repeats {token} already carried by an earlier probe")
            seen_tokens |= probe_assert_tokens(probe)

    violations += _monitor_closes_findings(entries)

    if violations:
        for v in violations:
            print(f"  FAIL: {v}")
        failed.append("Source registry CI guard")
    else:
        print(
            f"  PASS: {literal_count} hardcoded source value(s) registered "
            f"({len(valid_ids)} entries, {len(scanned_files)} files scanned, {probe_count} acceptance probe(s) checked, "
            f"{sum(reference_counts.values())} agent reference(s) read)"
        )
