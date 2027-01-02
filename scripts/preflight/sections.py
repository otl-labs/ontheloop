"""The preflight sections that only one repository has.

A repository lists its own sections as SECTIONS in the module REPOSITORY_SECTIONS, which is loaded by name and need not be
there. The report holds each section's keys and, under `repository_sections`, what became of them: a module that cannot be
used fails preflight, and a section that failed, in collecting or in printing, has every key it declares as null, never as
an empty answer, and named in `unavailable`. Neither stops preflight before its report is written. Only the error of a
section that closes recs is raised, and `refused_closes` names each close that was refused, which fails preflight too.
`not_provided` names each of SECTION_KEYS that no section here has. Only those keys may be absent without a fault.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from typing import Any

REPOSITORY_SECTIONS = "scripts.preflight._repository_sections"
REPORT_KEY = "repository_sections"
# The report keys that only a repository's own section provides.
SECTION_KEYS = (
    "ci_rca_abstention_gauge",
    "ci_rca_back_validation",
    "ci_rca_dispute_recs",
    "ci_rca_escape_mode_gauge",
    "ci_rca_likely_resolved_recs",
    "ci_rca_liveness_alert",
    "ci_rca_open_total",
    "ci_rca_probe_health_escalation",
    "ci_rca_recs",
    "ci_rca_telemetry",
    "ci_rca_undetermined_recs",
    "ci_rca_undetermined_total",
    "ci_rca_unresolved_recs",
    "convergence_health",
    "convergence_rca_gap_alert",
    "convergence_sensor_liveness_alert",
    "data_quality",
    "dedup_effectiveness_escalation",
    "dedup_effectiveness_gauge",
    "dependabot_stranded_prs",
    "endstate_drift",
    "forward_fix_recursion_alert",
    "platform_roadmap",
    "s3_log_bucket_set",
    "terraform_pending",
)


@dataclass(frozen=True)
class Inputs:
    """What preflight hands to every section: the caller's choice of detail, and what it has already read.

    recs_rows is None when the recs could not be read, never an empty list.
    """

    roadmap_detail: str
    creds_status: str
    recs_rows: list[dict] | None
    recent_main_commits: list[dict]
    latest_decision_ts: str | None


@dataclass(frozen=True)
class Section:
    """One section. Only one that may close a rec gives refused_closes, which names the keys whose close was refused.

    health prints what the section has to say when preflight runs for a health check alone.
    """

    name: str
    keys: tuple[str, ...]
    collect: Callable[[Inputs], dict[str, Any]]
    show: Callable[[dict[str, Any]], None]
    refused_closes: Callable[[dict[str, Any]], list[str]] | None = None
    health: Callable[[], None] | None = None


@dataclass(frozen=True)
class Collected:
    """What loading the module gave, and each section with its values or the reason it has none."""

    status: str
    reason: str | None = None
    outcomes: tuple[tuple[Section, dict[str, Any], str | None], ...] = ()


def _reason(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def _collect_one(section: Section, inputs: Inputs) -> tuple[Section, dict[str, Any], str | None]:
    try:
        values = section.collect(inputs)
        if set(values) != set(section.keys):
            raise ValueError(f"returned the keys {sorted(values)}, not the declared {sorted(section.keys)}")
        return section, values, None
    except Exception as exc:  # noqa: BLE001 -- a failed section never stops a session: its keys are null and add_to names the reason
        if section.refused_closes is not None:
            raise
        return section, {}, _reason(exc)


def _load() -> tuple[Section, ...] | Collected:
    """The repository's sections, or the state that stands for having none."""
    try:
        if importlib.util.find_spec(REPOSITORY_SECTIONS) is None:
            return Collected("not_installed")
        sections = tuple(importlib.import_module(REPOSITORY_SECTIONS).SECTIONS)
        if strays := sorted({type(entry).__name__ for entry in sections if not isinstance(entry, Section)}):
            raise TypeError(f"SECTIONS holds entries that are no Section: {strays}")
    except Exception as exc:  # noqa: BLE001 -- never read as absent: add_to names the reason and preflight exits 1
        return Collected("failed", _reason(exc))
    return sections


def _print_unusable(collected: Collected) -> None:
    print(f"CRITICAL: {REPOSITORY_SECTIONS} cannot be used: {collected.reason}")


def show_health() -> None:
    """Print what each section has to say for a health check, without reading or writing a report."""
    sections = _load()
    if isinstance(sections, Collected):
        if sections.status == "failed":
            _print_unusable(sections)
        return
    for section in sections:
        if section.health is not None:
            section.health()


def collect(inputs: Inputs) -> Collected:
    """Load the repository's sections and run them side by side, four at a time at most."""
    sections = _load()
    if isinstance(sections, Collected):
        return sections
    with ThreadPoolExecutor(max_workers=4) as pool:
        # A worker starts without the caller's context, which names the project (use_project), so each run brings a copy.
        runs = [pool.submit(copy_context().run, _collect_one, section, inputs) for section in sections]
        return Collected("ok", outcomes=tuple(run.result() for run in runs))


def add_to(report: dict[str, Any], collected: Collected) -> bool:
    """Put every section's keys and state into the report and print its lines. False when preflight has to fail."""
    keys = [*report, REPORT_KEY, *(key for section, _, _ in collected.outcomes for key in section.keys)]
    names = [section.name for section, _, _ in collected.outcomes]
    if repeated := sorted({key for key in keys if keys.count(key) > 1}):
        collected = Collected("failed", f"report keys declared twice: {repeated}")
    elif repeated := sorted({name for name in names if names.count(name) > 1}):
        collected = Collected("failed", f"section names declared twice: {repeated}")
    states: dict[str, dict[str, str]] = {}
    refused: list[str] = []
    unavailable: list[str] = []
    for section, values, reason in collected.outcomes:
        if reason is None:
            refused += section.refused_closes(values) if section.refused_closes else []
            try:
                section.show(values)
            except Exception as exc:  # noqa: BLE001 -- as in _collect_one: the report is still written
                values, reason = {}, f"its lines cannot be printed: {_reason(exc)}"
        if reason is not None:
            unavailable += section.keys
            print(f"Preflight section {section.name} FAILED, its report keys are null: {reason}", file=sys.stderr)
        report.update(dict.fromkeys(section.keys) | values)
        states[section.name] = {"status": "ok"} if reason is None else {"status": "failed", "reason": reason}
    unusable = collected.status == "failed"
    report[REPORT_KEY] = {
        "status": collected.status,
        "reason": collected.reason,
        "sections": states,
        "not_provided": [] if unusable else [key for key in SECTION_KEYS if key not in report],
    }
    report[REPORT_KEY] |= {k: v for k, v in {"unavailable": unavailable, "refused_closes": refused}.items() if v}
    if unusable:
        _print_unusable(collected)
    return not unusable and not refused
