"""Warn when a pull request's checks other than tests have grown slower, whatever machines the runs drew (rec-8000).

The newest page of selection manifests, which the budget ingest already downloads, is read as one sample per run: its
non-test seconds divided by how slow its machine was. Runs are compared only with their own kind, because a plans-only change
runs far fewer checks than any other, so a busier week of code does not read as growth. When a kind's median passes `line`
times its level in ontheloop/checks/non_test_levels.yaml, one budget_breach rec is filed. Its closing probe passes once the rec
has not been written for seven days, so while newer runs are still over the line the open rec is rewritten once a day. A kind
with fewer than its min_runs in the window is not judged, so its open rec is not rewritten then.
Accepting the growth is an edit to the levels file with its new date.

The run's own code writes its manifest, so one run can misreport itself; moving a median takes half a page. A sample that
does not read as numbers is left out. A manifest keeps the ten slowest phases, so a check that grew outside them is not named.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import yaml

from scripts.checks import _common
from scripts.checks._budget_recs import _find_open_budget_breach_rec, breach_acceptance
from scripts.checks.deps import runner_speed
from scripts.convergence_health.budget_episode import is_phase_name
from scripts.paths import role_rel

BRANCH = "every branch"
PHASE = "non_test_growth"
_PLANS = "docs/plans/"
_REFRESH = timedelta(days=1)
_BLIND = 40
_BLIND_MESSAGE = (
    "scripts.convergence_health.non_test_growth: none of the {count} runs in the window holds a usable speed reading, so "
    "growth cannot be judged -- refusing to report that as no growth (Decision 55 anti-masking)."
)


def load_levels() -> dict[str, Any]:
    """The recorded levels; a missing or unreadable file raises, so the step goes red instead of reading as no growth."""
    return dict(yaml.safe_load((_common.ROOT / role_rel("non_test_levels")).read_text(encoding="utf-8")))


@dataclass(frozen=True)
class Sample:
    kind: str
    created_at: str
    seconds: float
    slowness: float
    phases: dict[str, float]


def sample_from(budget: dict[str, Any], artifact: dict[str, Any]) -> Optional[Sample]:
    """One run's non-test seconds at usual speed, or None when the block holds no usable reading. Never raises."""
    try:
        slowness = runner_speed.slowness(budget.get("runner_speed"))
        seconds = float(budget["elapsed_s"]) - float(budget["test_s"]) - float(budget["escalation_s"])
        if slowness is None or not (0 < slowness < math.inf and 0 < seconds < math.inf):
            return None
        files = budget.get("diff_manifest") or []
        whole = bool(files) and len(files) == budget.get("diff_file_count")
        plans = whole and all(str(name).startswith(_PLANS) for name in files)
        phases = {
            name: float(spent) / slowness
            for name, spent in (budget.get("phase_times") or {}).items()
            if is_phase_name(name) and math.isfinite(float(spent))
        }
        return Sample(
            "plans" if plans else "code", str(artifact.get("created_at") or ""), seconds / slowness, slowness, phases
        )
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        return None


def _grown_phases(samples: list[Sample], then: dict[str, float]) -> str:
    now = {
        name: statistics.median(s.phases[name] for s in samples if name in s.phases)
        for name in {name for s in samples for name in s.phases if name != "pytest_diff"}
        if sum(name in s.phases for s in samples) * 2 >= len(samples)
    }
    rose = sorted(((now[name] - then.get(name, 0.0), name) for name in now), reverse=True)
    named = [
        f"{name} {now[name]:.0f} s" + (f" (was {then[name]:.0f})" if name in then else " (not listed then)")
        for gain, name in rose[:5]
        if gain >= 1
    ]
    return ", ".join(named) or "none of the ten slowest checks, so the growth is spread over smaller ones"


def findings(samples: list[Sample]) -> list[str]:
    """What no longer holds, one sentence each; empty while every recorded level holds or has too few runs to judge."""
    levels = load_levels()
    found: list[str] = []
    for kind, level in levels["kinds"].items():
        mine = [s for s in samples if s.kind == kind]
        if len(mine) < level["min_runs"]:
            continue
        now_s, then_s = statistics.median(s.seconds for s in mine), level["median_s"]
        if now_s > levels["line"] * then_s:
            found.append(
                f"{level['what']} take {now_s:.0f} s at usual speed, {now_s / then_s - 1:.0%} more than the {then_s:.0f} s of "
                f"{level['dated']} ({len(mine)} runs; most of it: {_grown_phases(mine, level['phases'])})"
            )
    if len(samples) >= max(level["min_runs"] for level in levels["kinds"].values()):
        slowness = statistics.median(s.slowness for s in samples)
        if not 1 / levels["machine_line"] <= slowness <= levels["machine_line"]:
            found.append(
                f"the usual machine is {slowness:.2f} times as slow as the one runner_speed.USUAL_PARSE_MS was taken on, so "
                "re-derive that constant and these levels together"
            )
    return found


def newer_than(samples: list[Sample], moment: datetime) -> list[Sample]:
    """The samples taken after `moment`; one whose time does not read is left out."""
    kept = []
    for sample in samples:
        try:
            if datetime.fromisoformat(sample.created_at) > moment:
                kept.append(sample)
        except (TypeError, ValueError):
            continue
    return kept


def rec_fields(found: list[str]) -> dict[str, Any]:
    return {
        "title": f"Fast-tier budget drift: checks other than tests have grown on {BRANCH}",
        "file": role_rel("non_test_levels"),
        "status": "open",
        "source": "budget_breach",
        "effort": "S",
        "priority": "Medium",
        "risk": "low",
        "automatable": False,
        "tags": load_levels()["rec_tags"],
        "context": (
            f"The newest pr-validate runs no longer match the recorded levels: {'; '.join(found)}. "
            f"Branch: {BRANCH}. Dominant phase: {PHASE}. "
            "No run has to have failed: this is the warning before the 270 s non-test limit does. Make the named checks "
            "cheaper, or accept the growth by editing ontheloop/checks/non_test_levels.yaml with its new "
            "date. This rec is rewritten once a day while newer runs are still above the line, and closing it without "
            "either files a new one."
        ),
        "acceptance": breach_acceptance(PHASE),
    }


def warn(
    samples: list[Optional[Sample]],
    portal_caller: Optional[Callable[[str, dict[str, Any]], Any]] = None,
    open_recs: Optional[list[dict[str, Any]]] = None,
    resolved_recs: Optional[list[dict[str, Any]]] = None,
    profile: Optional[str] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """File one rec when a recorded level no longer holds, or rewrite the open one; the reader is asked only then.

    `samples` holds one entry per run, None for a run without a usable reading; `judged` counts the others by kind, and
    `not_judged` means no kind had enough. Once a rec exists only runs newer than its last write count, so a fix is judged on
    the runs that have it.
    """
    from scripts.convergence_health import budget_ingest as ingest  # noqa: PLC0415 -- it imports this module

    usable = [sample for sample in samples if sample is not None]
    if not usable and len(samples) >= _BLIND:
        raise RuntimeError(_BLIND_MESSAGE.format(count=len(samples)))
    judged = dict(Counter(sample.kind for sample in usable))

    def outcome(decision: str, rec_id: Any = None) -> dict[str, Any]:
        return {"action": decision, "rec_id": rec_id, "judged": judged}

    if not usable or all(judged.get(kind, 0) < level["min_runs"] for kind, level in load_levels()["kinds"].items()):
        return outcome("not_judged")
    found = findings(usable)
    if not found:
        return outcome("none")
    rows = ingest.find_recs("budget_breach", profile=profile) if open_recs is None else open_recs
    existing = _find_open_budget_breach_rec(rows, BRANCH, PHASE)
    if existing is None:
        resolved = ingest._fetch_resolved_budget_recs(BRANCH, profile=profile) if resolved_recs is None else resolved_recs
        earlier = ingest._resolved_matches(resolved, BRANCH, PHASE)
    else:
        earlier = [existing]
    decision, rec_id = ("file", None) if existing is None else ("update", existing["id"])
    if earlier:
        written = ingest._last_write(earlier)
        found = findings(newer_than(usable, written))
        if existing is not None and (not found or datetime.now(timezone.utc) - written < _REFRESH):
            return outcome("unchanged", rec_id)
        if not found:
            return outcome("drop", earlier[0]["id"])
    fields = rec_fields(found)
    if dry_run:
        label = ingest._DRY_RUN_LABELS[decision]
        print(f"[convergence_health] budget_ingest DRY-RUN {label}: {json.dumps(fields, sort_keys=True)}")
        return outcome(label, rec_id)
    if existing is not None:
        ingest._portal_update(str(rec_id), {"title": fields["title"], "context": fields["context"]}, portal_caller, profile)
        return outcome("update", rec_id)
    return outcome("file", ingest._portal_file(fields, portal_caller, profile))
