"""Source-registry CI guard: the complete producer-module scan set's
hardcoded source string literals (Decision 104, extended by Decision 124, widened by
PLAN-convergence-health-prod-drift-red / Decision 170)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

from scripts.checks import _common, registry
from scripts.paths import contract_rel, role_rel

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


def _entry_findings(entries: Any) -> list[str]:
    """One string per malformed, duplicate, misspelt or badly joined registry entry."""
    where = role_rel("source_registry")
    if not isinstance(entries, list):
        return [f"{where} entries is not a list"]
    from scripts.ops_portal.rec_write_guidance import registry_ids  # noqa: PLC0415

    live, _ = registry_ids(entries)
    findings: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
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


def _persona_references(data: Any) -> Iterator[str]:
    """executor-personas.yaml: every personas[].registry_key."""
    rows = data["personas"]
    if not isinstance(rows, list):
        raise TypeError("personas is not a list")
    for row in rows:
        if "registry_key" in row.keys():
            yield row["registry_key"]


def _surface_references(data: Any) -> Iterator[str]:
    """config/agents.yaml: every surfaces[].agent."""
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
            names = list(read(yaml.safe_load(path.read_text(encoding="utf-8"))))
            if not all(isinstance(name, str) for name in names):
                raise TypeError(f"a {what} is not a string")
        except (OSError, UnicodeDecodeError, yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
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

    Also checks the registry's own entries (_entry_findings) and the lists that name agents
    (_reference_findings). examined() counts source literals only, not entries or references.
    """
    import yaml as _yaml

    from scripts.ops_portal.rec_write_guidance import registry_ids  # noqa: PLC0415

    print("\n=== Source registry CI guard ===")

    registry_path = _common.ROOT / role_rel("source_registry")
    if not registry_path.exists():
        print(f"  FAIL: {registry_path} not found -- create source_registry.yaml first")
        failed.append("Source registry CI guard")
        registry.skipped("source_registry.yaml not found")
        return

    registry_data = _yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    entries = registry_data.get("entries", []) if isinstance(registry_data, dict) else None
    violations: list[str] = _entry_findings(entries)
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    live, legacy = registry_ids(entries)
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
                violations.append(f"{rel_label} hardcoded source '{literal}' not in source_registry.yaml")
            elif literal in legacy:
                violations.append(f"{rel_label} hardcoded source '{literal}' is a legacy id{_use_instead(legacy[literal])}")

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
