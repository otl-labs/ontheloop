"""The project's context counts and its provisional contracts that are due, for the preflight report."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts import decisions_md, paths


def _one_line(exc: object) -> str:
    """Collapse an exception (or any object) to a single whitespace-normalised line.

    A multi-line exception message would fragment one attributed WARN into several unattributed
    continuation lines, which is the opposite of the attribution this module owes.
    """
    return " ".join(str(exc).split())


def read_context_files(open_recs_count: int | None = None) -> dict:
    """Read key context documents and return a summary dict for plan.prompt.md.

    Args:
        open_recs_count: Open-recs count from the open_recs_tally row preflight already fetched, or None
            when unavailable. No reader call is made here (Decision 215).

    Returns:
        Dict with keys: roadmap_phase, open_decisions_count,
        recommendations_count.
    """
    # roadmap_phase: extract current phase header from the roadmap role (docs/ROADMAP-PLATFORM.yaml).
    # The YAML has no "## Phase" markdown headers, so this resolves to "unknown" in production --
    # an honest result; the phase-equivalent signal today is the platform `active_tier`.
    roadmap_phase = "unknown"
    roadmap_file = paths.role("roadmap")
    if roadmap_file.exists():
        content = roadmap_file.read_text(encoding="utf-8", errors="replace")
        # Look for "## Phase X.Y: ..." headers that are not completed/archived
        phase_matches = re.findall(r"^## (Phase [^\n]+)", content, re.MULTILINE)
        if phase_matches:
            roadmap_phase = phase_matches[0].strip()

    # open_decisions_count: count decision headers not marked Decided/Resolved/Closed.
    # Enumeration is the shared decisions_md.iter_decision_headings() grammar (DAF-03 /
    # PLAN-daf-authoring-grammar) -- the local open/closed paren heuristic below is unchanged.
    open_decisions_count = 0
    decisions_file = paths.role("decisions")
    if decisions_file.exists():
        content = decisions_file.read_text(encoding="utf-8", errors="replace")
        for heading_match in decisions_md.iter_decision_headings(content):
            header = heading_match.group(0)
            if not re.search(r"\(Decided\)|\(Resolved\)|\(Closed\)|\(Done\)", header, re.IGNORECASE):
                open_decisions_count += 1

    # recommendations_count comes from the tally preflight already fetched; None when unavailable.
    recommendations_count = open_recs_count

    return {
        "roadmap_phase": roadmap_phase,
        "open_decisions_count": open_decisions_count,
        "recommendations_count": recommendations_count,
    }


def _scan_provisional_contracts(
    contracts_dir: Path | None = None,
    metrics_provider: Callable[[Any], dict[str, Any] | None] | None = None,
) -> list[str]:
    """Return contract ids whose provisional_v0 re_ratification_trigger is met.

    Reads local docs/contracts/ files only -- no warehouse reader, no credentials.
    ``metrics_provider`` is called PER CONTRACT with the doc to obtain a metrics dict;
    when absent (default), default_provisional_metrics supplies the live days-since metric.

    Deliberate exception to this module's compute/render split: the return type is list[str] and
    report[provisional_contracts_due] is a frozen top-level key whose VALUE type must not move, so
    the attribution is printed here rather than returned. Exactly one production call site, so
    printing in place is single-emission by construction.

    The per-contract try is INSIDE the loop, so one raising contract truncates nothing silently;
    the function-local imports are guarded separately from the directory and the loader, because
    either can raise for a malformed contracts tree and would otherwise abort session open. The
    directory probe and the mapping CONSUMPTION are guarded alongside the loader call rather than
    beside it, so an unstattable directory and a non-mapping return are named rather than raised.
    A healthy scan prints nothing.
    """
    unavailable = (
        "[WARN] provisional-contract scan UNAVAILABLE -- {why}; "
        "the due list is empty for that reason, not because nothing is due"
    )
    try:
        from scripts.contracts import load_all_contracts  # noqa: PLC0415
        from scripts.contracts_enforcement import (  # noqa: PLC0415
            default_provisional_metrics,
            evaluate_provisional_trigger,
        )
    except Exception as exc:  # noqa: BLE001
        print(unavailable.format(why=f"the contract machinery could not be imported ({_one_line(exc)})"), file=sys.stderr)
        return []

    target_dir = contracts_dir if contracts_dir is not None else paths.contracts_dir()

    # The is_dir probe sits in its OWN guard: Path.is_dir re-raises any OSError outside (ENOENT,
    # ENOTDIR, EBADF, ELOOP), and a stat that failed is not a loader that failed, so the two get
    # distinct attributions. The loader call and its .items() CONSUMPTION (a non-mapping return
    # raises AttributeError there) share the second guard, whose one clause names the loader.
    try:
        if not target_dir.is_dir():
            print(unavailable.format(why=f"{target_dir} is not a directory"), file=sys.stderr)
            return []
    except OSError as exc:
        print(unavailable.format(why=f"{target_dir} could not be read ({_one_line(exc)})"), file=sys.stderr)
        return []
    try:
        contracts = [(str(contract_id), doc) for contract_id, doc in load_all_contracts(target_dir).items()]
    except Exception as exc:  # noqa: BLE001
        print(unavailable.format(why=f"load_all_contracts failed ({_one_line(exc)})"), file=sys.stderr)
        return []

    due: list[str] = []
    failures: list[str] = []
    for contract_id, doc in contracts:
        try:
            metrics = metrics_provider(doc) if metrics_provider else default_provisional_metrics(doc)
            met, _ = evaluate_provisional_trigger(doc, metrics)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{contract_id}: {_one_line(exc)}")
            continue
        if met:
            due.append(contract_id)

    if failures:
        print(
            f"[WARN] provisional-contract scan INCOMPLETE -- {len(failures)} of {len(contracts)} contract(s) "
            f"failed to evaluate (first: {failures[0]}); the due list is partial, not clean",
            file=sys.stderr,
        )
    return due
