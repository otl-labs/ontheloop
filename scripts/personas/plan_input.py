"""The plan_critic input provider (docs/contracts/personas/plan_critic.yaml; PLAN-plan-critic-add).

Pure: no network and no token. Head files are read only as bytes through snapshot.read_bytes and parsed as YAML data,
never imported or run; every rule document and every scope file is read at base_root, the trusted main checkout, so a
plan branch behind main is judged against current files. Lives in the shell package outside the persona image's
build.copy, so persona code stays GitHub-agnostic (Decision 205 cl.2).
"""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ontheloop.paths import contract_rel
from scripts.personas import egress_trees, execute, materialise, persona_index, plan_index, route, snapshot
from scripts.personas.materialise import Unusable
from scripts.personas.rescout import SLUG_RE
from scripts.roadmap import approved_words, plan_obligations, review_page, scope_projection

CONTRACT = "docs/contracts/personas/plan_critic.yaml"
PROJECT_CONTEXT = persona_index.rel("project_context")
NORTH_STAR = contract_rel("north-star.yaml")
DECISIONS = persona_index.rel("decisions")
ROADMAP = persona_index.rel("roadmap")
DEPLOY_PATHS = contract_rel("deploy-paths.yaml")
DECISION_ENTRY = contract_rel("decision-entry.yaml")
DECISION_KIND = contract_rel("decision-kind.yaml")
ITEM_ID = re.compile(r"\b(T-?[0-9]+\.[0-9]+[a-z]?)\b")
EMPTY_JSON = "{}"


def _incomplete(detail: str) -> Unusable:
    return Unusable("input_incomplete", detail)


def _base_read(base: Path, rel: str) -> str:
    try:
        text = (base / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Unusable("input_unusable", f"{rel} is unreadable at the base") from exc
    if not text.strip():
        raise Unusable("input_unusable", f"{rel} is empty at the base")
    return text


def _base_yaml(base: Path, rel: str) -> Any:
    try:
        return yaml.safe_load(_base_read(base, rel))
    except yaml.YAMLError as exc:
        raise Unusable("input_unusable", f"{rel} does not parse at the base") from exc


def _dig(doc: Any, *keys: str) -> Any:
    for key in keys:
        doc = doc.get(key) if isinstance(doc, dict) else None
    return doc


def _head_text(root: Path, rel: str) -> str | None:
    try:
        data = snapshot.read_bytes(root, rel)
        return None if data is None else data.decode("utf-8")
    except (snapshot.SnapshotRefused, UnicodeDecodeError) as exc:
        raise Unusable("input_unusable", f"{rel} is not a readable text file at head") from exc


def _scope_paths(plan: dict[str, Any]) -> list[str]:
    scope = plan.get("scope")
    rows = scope if isinstance(scope, list) else []
    return [r["file"] for r in rows if isinstance(r, dict) and isinstance(r.get("file"), str)]


def _clean_path(token: str) -> str | None:
    path = PurePosixPath(token)
    if (
        not token
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in token
        or "\x00" in token
        or str(path) != token.rstrip("/")
    ):
        return None
    return str(path)


def _in_tree_main(rel: str) -> bool:
    skipped = egress_trees._skipped  # noqa: SLF001 - the one skip rule tree main applies; no public name
    return not any(skipped(part, stat.S_IFREG) for part in PurePosixPath(rel).parts)


def _scope_files(base: Path, plan: dict[str, Any], plan_text: str) -> str:
    entries: list[plan_index.ScopeEntry] = []
    for token in _scope_paths(plan):
        rel = _clean_path(token)
        if rel is None:
            continue
        header = f"=== {rel} ==="
        if not _in_tree_main(rel):
            entries.append(plan_index.ScopeEntry(rel, f"{header}\n(not in tree main)", None))
            continue
        try:
            data = snapshot.read_bytes(base, rel)
        except snapshot.SnapshotRefused:
            entries.append(plan_index.ScopeEntry(rel, f"{header}\n(not a regular file at main)", None))
            continue
        if data is None:
            entries.append(plan_index.ScopeEntry(rel, f"{header}\n(absent at main)", None))
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            entries.append(plan_index.ScopeEntry(rel, f"{header}\n(not UTF-8 at main)", None))
            continue
        entries.append(plan_index.ScopeEntry(rel, f"{header}\n{text}", text))
    preamble = plan_index.build(entries, plan_text, base, _clean_path, _in_tree_main)
    return preamble + "\n".join(e.block for e in entries)


def _record(sidecar_text: str | None) -> str:
    if sidecar_text is None:
        return ""
    try:
        sidecar = approved_words.parse_sidecar(sidecar_text)
        approved = approved_words.approved_digest(sidecar)
        return (
            f"digest={approved_words.digest(sidecar)} blocks={len(sidecar.blocks)}\n"
            f"approved={approved}\nfingerprint={review_page.fingerprint(approved)}"
        )
    except (approved_words.ApprovedTextError, ValueError) as exc:
        raise Unusable("input_unusable", "the approved-text sidecar does not parse") from exc


def _roadmap_items(base: Path, plan: dict[str, Any]) -> str:
    from scripts.roadmap import platform_roadmap  # noqa: PLC0415

    try:
        doc = platform_roadmap.load(base / ROADMAP)
        named_text = " ".join([str(plan.get("phase") or ""), *(str(c) for c in plan.get("context") or [])])
        named = set(ITEM_ID.findall(named_text))
        rows = {r["id"]: r for r in scope_projection.project_items(doc.tier_items, _scope_paths(plan))}
        for item in doc.tier_items:
            if item.id in named and item.id not in rows:
                (row,) = scope_projection.project_items([item.model_copy(update={"files_in_scope": ["."]})], ["."])
                row["matched"] = []
                rows[item.id] = row
    except Exception as exc:  # noqa: BLE001 - any failure is a blob that is present but unusable
        raise Unusable("input_unusable", f"the roadmap projection failed ({type(exc).__name__})") from exc
    fields = list(scope_projection.PROJECTED_FIELDS)
    ordered = [{k: rows[i][k] for k in fields} for i in sorted(rows)]
    return yaml.safe_dump({"items": ordered}, sort_keys=False, allow_unicode=True) if ordered else "items: []\n"


def _plan_obligations(root: Path, plan_path: str) -> str:
    try:
        report = plan_obligations.build_report(root / plan_path, data_root=root)
    except Exception as exc:  # noqa: BLE001 - build_report never raises; a fault is unusable, never silent
        raise Unusable("input_unusable", f"the plan_obligations report failed ({type(exc).__name__})") from exc
    if not report.strip():
        raise Unusable("input_unusable", "the plan_obligations report is empty")
    return report


def _affected(plan: dict[str, Any]) -> str:
    from scripts import lambda_manifest  # noqa: PLC0415

    try:
        found = lambda_manifest.compute_affected_artifacts(_scope_paths(plan))
        if not found:
            return EMPTY_JSON
        manifests = lambda_manifest.load_all()
        out = {slug: {"files": files, "status": manifests[slug].status} for slug, files in sorted(found.items())}
    except Exception as exc:  # noqa: BLE001
        raise Unusable("input_unusable", f"the affected-artifact read failed ({type(exc).__name__})") from exc
    return json.dumps(out, sort_keys=True)


def _governance(base: Path) -> str:
    paths = _base_yaml(base, DEPLOY_PATHS)
    entry = _base_yaml(base, DECISION_ENTRY)
    kind = _base_yaml(base, DECISION_KIND)
    picked = {
        DEPLOY_PATHS: {"admin_out_of_band": _dig(paths, "admin_out_of_band")},
        DECISION_ENTRY: {
            "significance": {
                "routing": _dig(entry, "significance", "routing"),
                "routing_rule": _dig(entry, "significance", "routing_rule"),
            },
            "metadata_envelope": {
                "field_shapes": {
                    "serves": {"verification": _dig(entry, "metadata_envelope", "field_shapes", "serves", "verification")}
                }
            },
        },
        DECISION_KIND: {"test": _dig(kind, "test"), "own_clauses": _dig(kind, "own_clauses")},
    }
    return yaml.safe_dump(picked, sort_keys=False, allow_unicode=True)


def main_context(base: Path, plan: dict[str, Any]) -> dict[str, str]:
    """The critic's context fields that depend on main and the plan alone (the plan_critic carry hashes them)."""
    return {
        "project_context": _base_read(base, PROJECT_CONTEXT),
        "north_star": _base_read(base, NORTH_STAR),
        "roadmap_items": _roadmap_items(base, plan),
        "affected_artifacts": _affected(plan),
        "governance_contracts": _governance(base),
    }


def build(root: Path, ctx: dict[str, Any]) -> dict[str, Any]:
    base = execute.trusted_root(ctx.get("base_root"))
    plan_paths = list(ctx.get("plan_paths") or [])
    fields = materialise.shared_fields(root, ctx["resolution"], plan_paths)
    plan_text = fields["plan"]
    if not plan_text.strip():
        raise _incomplete("the change carries no plan to judge")
    plan = route.parse_plan(plan_text)
    slug = plan.get("slug") if plan else None
    if plan is None or not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise Unusable("input_unusable", "the plan does not parse as data or has no usable slug")
    sidecar = _head_text(root, approved_words.sidecar_rel(slug))
    return {
        "approved_text": sidecar or "",
        "approved_text_record": _record(sidecar),
        "scope_files": _scope_files(base, plan, plan_text),
        "decisions": _base_read(base, DECISIONS),
        "plan_obligations": _plan_obligations(root, plan_paths[0]),
        **main_context(base, plan),
    }


materialise.PROVIDERS["plan_critic"] = build
# timing trial, never merged
