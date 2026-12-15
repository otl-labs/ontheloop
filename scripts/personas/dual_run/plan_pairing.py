"""Plan-PR facts and pairing for rows with unit plan_pr: each head's plan, gate row, recomputed subject key and rounds.

The Actions side is the verdict App's check run on a plan PR head (findings rows keyed by subject_sha); the in-session side
is the telemetry run whose printed scout_input_fingerprint equals the plan's last gate_rounds row of the row's gate at that
head. The head's fingerprint is recomputed by scripts.roadmap.plan_fingerprint (Decision 288's single extractor) from the
plan's own cites over main at the Actions run's base sha; unequal is stale_scout. No GitHub write, no warehouse write.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Callable
from typing import Any

import yaml

from scripts.persona_contracts.findings import FindingRow
from scripts.personas.dual_run.judge import Finding, PrFacts, Review
from scripts.personas.dual_run.registration import Row
from scripts.roadmap import approved_words, plan_edges, plan_fingerprint

PLAN_RE = re.compile(r"^docs/plans/PLAN-([^/]+)\.yaml$")
GATES = {"decision_scout": "decision-scout", "plan_critic": "plan-critique"}
FINDING_KINDS = ("contradiction", "spirit", "roadmap", "finding")
ShowAt = Callable[[str, str], str | None]
FP_ERRORS = (
    plan_fingerprint.FingerprintError,
    plan_edges.PlanEdgesError,
    approved_words.ApprovedTextError,
    yaml.YAMLError,
    KeyError,
    TypeError,
    ValueError,
)


def plan_paths(changed: tuple[str, ...]) -> list[str]:
    return [p for p in changed if PLAN_RE.match(p)]


def sidecar_path(plan_path: str) -> str:
    return f"docs/plans/approved/{PLAN_RE.match(plan_path).group(1)}.yaml"  # type: ignore[union-attr]


def plan_blob(text: str) -> str:
    """The git blob sha of a plan's text (subject key plan_blob, rec-5762's)."""
    body = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(body) + body, usedforsecurity=False).hexdigest()


def gate_row_fingerprint(plan: Any, gate: str) -> str | None:
    """scout_input_fingerprint of the plan's last gate_rounds row of the gate, else None."""
    rows = plan.get("gate_rounds") if isinstance(plan, dict) else None
    if not isinstance(rows, list):
        return None
    mine = [r for r in rows if isinstance(r, dict) and r.get("gate") == gate and r.get("scout_input_fingerprint")]
    return str(mine[-1]["scout_input_fingerprint"]) if mine else None


def recomputed_fingerprint(plan: Any, sidecar_text: str | None, tree: plan_fingerprint.Tree) -> str | None:
    """The head plan's fingerprint over main's tree with the plan's own cites, else None when it cannot be computed."""
    try:
        sidecar = approved_words.parse_sidecar(sidecar_text) if sidecar_text else None
        return plan_fingerprint.fingerprint(plan_fingerprint.projection(plan, tree, sidecar))
    except FP_ERRORS:
        return None


def tree_loader(show: ShowAt) -> Callable[[str], plan_fingerprint.Tree | None]:
    """base sha -> main's Tree at that sha, cached per sha; None when the tree cannot be read."""
    cache: dict[str, plan_fingerprint.Tree | None] = {}

    def load(base: str) -> plan_fingerprint.Tree | None:
        if base not in cache:
            try:
                cache[base] = plan_fingerprint.load_tree_at(lambda rel: show(base, rel))
            except (plan_fingerprint.FingerprintError, plan_edges.PlanEdgesError, OSError):
                cache[base] = None
        return cache[base]

    return load


def scout_finding(row: FindingRow) -> Finding:
    return Finding("", None, row.severity, row.finding_id, row.kind, row.anchor)


def reviews(
    rows: list[FindingRow],
    agent_type: str,
    lane: str,
    key_of: Callable[[FindingRow], str | None],
    valid: tuple[str, ...],
) -> dict[str, list[Review]]:
    """Reviews per subject key (a head sha, or a printed fingerprint): one per run_ref, the verdict row plus its findings."""
    grouped: dict[tuple[str, str], list[FindingRow]] = defaultdict(list)
    for row in rows:
        key = key_of(row)
        if row.lane == lane and row.agent_type == agent_type and row.run_ref and key:
            grouped[(key, row.run_ref)].append(row)
    out: dict[str, list[Review]] = defaultdict(list)
    for (key, ref), group in sorted(grouped.items()):
        verdict = next((r for r in group if r.kind == "verdict"), None)
        if verdict is None:
            continue
        out[key].append(
            Review(
                run_ref=ref,
                verdict=verdict.verdict,
                findings=tuple(scout_finding(r) for r in group if r.kind in FINDING_KINDS),
                parsed=verdict.parse_status == "parsed",
                dirty=verdict.subject_dirty,
                definition_sha256=verdict.definition_sha256,
                served_model=verdict.served_model,
                run_outcome=verdict.run_outcome,
                valid_verdicts=valid,
                cites=tuple(sorted(r.anchor for r in group if r.kind == "cite" and r.anchor)),
                source_event_id=verdict.source_event_id,
            )
        )
    return out


_SCOUT_ITEM = re.compile(r"^(decision[- ])?scout\b", re.IGNORECASE)


def plan_cites(plan: Any, tree: plan_fingerprint.Tree) -> tuple[str, ...] | None:
    """The plan's cites as dec:N (clause suffix dropped) from Decision 288's extractor, None when it fails."""
    try:
        cites = plan_edges.extract_edges(plan, tree.edge_map).cites
    except FP_ERRORS:
        return None
    return tuple(sorted({c.split("#", 1)[0] for c in cites}))


def _leaves(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [x for v in node.values() for x in _leaves(v)]
    if isinstance(node, list):
        return [x for v in node for x in _leaves(v)]
    return []


def final_plan_text(text: str | None) -> str | None:
    """The plan's string leaves joined by newlines, without gate_rounds, cites or transcribed scout context items."""
    try:
        plan = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return None
    if not isinstance(plan, dict):
        return None
    body = {k: v for k, v in plan.items() if k not in ("gate_rounds", "cites")}
    context = body.get("context")
    if isinstance(context, list):
        body["context"] = [c for c in context if not (isinstance(c, str) and _SCOUT_ITEM.match(c.strip()))]
    return "\n".join(_leaves(body))


def enrich(
    pr: PrFacts,
    row: Row,
    persona: str,
    show_at: ShowAt,
    trees: Callable[[str], plan_fingerprint.Tree | None],
    rounds: dict[str, list[Review]],
    carried: dict[str, str] | None = None,
    rescout: frozenset[str] = frozenset(),
) -> None:
    """Set each head's subject key, in-session rounds and typed skip (multi_plan, carried, stale_scout) for a plan PR."""
    paths = plan_paths(pr.changed_paths)
    gate = GATES.get(persona, persona.replace("_", "-"))
    for head in pr.heads:
        if len(paths) > 1:
            head.skip_reason = "multi_plan"
            continue
        if not paths:
            continue
        if not head.actions and carried and head.sha in carried:
            head.skip_reason = "carried"
            head.carried_from = carried[head.sha] or None
            continue
        if not head.actions and head.sha in rescout:
            head.skip_reason = "not_routed"
            continue
        text = show_at(head.sha, paths[0])
        try:
            plan = yaml.safe_load(text) if text else None
        except yaml.YAMLError:
            plan = None
        if row.subject_key == "plan_blob":
            if text:
                head.subject_key = plan_blob(text)
            continue
        key = gate_row_fingerprint(plan, gate)
        if key is None:
            continue
        tree = trees(head.base_sha) if head.base_sha else None
        if tree is None or recomputed_fingerprint(plan, show_at(head.sha, sidecar_path(paths[0])), tree) != key:
            head.skip_reason = "stale_scout"
            continue
        head.subject_key = key
        head.in_session = rounds.get(key, [])
        if row.alignment_severities:
            head.plan_cites = plan_cites(plan, tree)
    if row.alignment_severities and len(paths) == 1 and pr.heads:
        last = max(pr.heads, key=lambda h: h.committed_at)
        pr.final_plan_text = final_plan_text(show_at(last.sha, paths[0]))


def rescout_heads(gaps: list[dict[str, str]], persona: str) -> frozenset[str]:
    """Head shas whose route's only verdict check was a re-scout-required failure."""
    return frozenset(g["head_sha"] for g in gaps if g.get("reason") == "rescout_required" and g.get("route") == persona)


def carried_origin(get: Callable[[str], tuple[int, bytes]], repo: str, app_id: int, head: str, route: str) -> str:
    """The head a carried check run of the route carries from (rescout.parse_input's carried_from); empty when unread."""
    import json

    from scripts.personas import rescout

    status, raw = get(f"/repos/{repo}/commits/{head}/check-runs?per_page=100")
    if status != 200:
        return ""
    for check in json.loads(raw).get("check_runs", []):
        output = check.get("output") or {}
        if (check.get("app") or {}).get("id") != app_id or check.get("name") != f"persona-verdict/{route}":
            continue
        if "carried from" not in str(output.get("title") or ""):
            continue
        record = rescout.parse_input(str(output.get("text") or ""))
        origin = record.get("carried_from") if record else None
        return str(origin) if origin else ""
    return ""
