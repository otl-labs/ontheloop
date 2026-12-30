"""Routing on the diff, never on the branch name (T4.2 c12; the merge gate's class from scripts.session.merge_checks).

Changed paths and status come from the compare API against the PR's base branch as it is now (the merge base the merge
gate diffs against at merge time). Persona ids and classes come only from merge_checks, so this module holds no
persona-id string literal (executor-personas.yaml implementation_binding landing_dirs rule).
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

import yaml

from scripts.personas import (
    critique_coupling,
    empty_run,
    execute,
    gate_check,
    move_listing,
    plan_critic_carry,
    rescout,
    resolve_pr,
)
from scripts.session import merge_checks

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = "tests/fixtures/persona_verdict/fixture_pr/"
DRILL_PATH = FIXTURE_DIR + "fallback_drill.txt"
PLAN_PATH = re.compile(r"docs/plans/PLAN-[^/]+\.yaml")
PLAN_SIZE_CAP = 512 * 1024
COMPARE_LIMIT = 300
MOVED_UNCHANGED = move_listing.MOVED_UNCHANGED
SCOPE_CONTRACT = "docs/contracts/implement-scope-boundary.yaml"
PERSONAS_CONTRACT = "docs/contracts/executor-personas.yaml"
ROUTES = Path("prepared") / "routes.json"
PLAN_INPUTS = "plan_inputs.json"
CI_PATH = ".github/workflows/ci.yml"
TRIGGER_PATH = ".github/workflows/persona-verdict-trigger.yml"
OVERRIDE_PATH = resolve_pr.OVERRIDE_WORKFLOW
UPSTREAM_PATHS = {CI_PATH: "ci", TRIGGER_PATH: "trigger", OVERRIDE_PATH: "override"}
CONFIG = "docs/contracts/project-configuration.yaml"
VERDICT_TITLE = merge_checks.VERDICT_TITLE


def changed_files(
    repo: str, base_ref: str, head_sha: str, token: str | None, patches: bool = False
) -> tuple[list[dict[str, Any]], bool, str]:
    """Return (files, unknown, merge_base_sha). Unknown means the list may be truncated.

    A list that reaches COMPARE_LIMIT is re-read from the git trees when a merge base is known (move_listing)."""
    spec = f"{urllib.parse.quote(base_ref, safe='/')}...{head_sha}"
    data = resolve_pr.get_json(f"/repos/{repo}/compare/{spec}?per_page=100&page=1", token)
    batch = data.get("files")
    if not isinstance(batch, list):
        return [], True, ""
    merge_base = str((data.get("merge_base_commit") or {}).get("sha") or "")
    files: list[dict[str, Any]] = [f for f in batch if isinstance(f, dict)]
    if len(files) >= COMPARE_LIMIT and merge_base:
        known, unknown = move_listing.listing(
            repo, files, merge_base, head_sha, token, ROOT, COMPARE_LIMIT, _fetch_text, parse_plan, PLAN_PATH, patches
        )
        return known, unknown, merge_base
    return files, len(files) >= COMPARE_LIMIT, merge_base


def path_set(files: list[dict[str, Any]]) -> set[str]:
    paths: set[str] = set()
    for item in files:
        for key in ("filename", "previous_filename"):
            if item.get(key):
                paths.add(str(item[key]))
    return paths


def _has_alias(text: str) -> bool:
    return any(
        isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None) for ev in yaml.parse(text, Loader=yaml.SafeLoader)
    )


def parse_plan(text: str | None) -> Any:
    """The parsed plan, or None when it is over the size cap, holds an alias or anchor, or does not parse."""
    if text is None or len(text.encode("utf-8")) > PLAN_SIZE_CAP:
        return None
    try:
        if _has_alias(text):
            return None
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def strip_permitted(doc: dict[str, Any], permitted: list[str]) -> dict[str, Any]:
    out = dict(doc)
    for field in permitted:
        if "[]." in field:
            head, _, tail = field.partition("[].")
            rows = out.get(head)
            if isinstance(rows, list):
                out[head] = [{k: v for k, v in r.items() if k != tail} if isinstance(r, dict) else r for r in rows]
        else:
            out.pop(field, None)
    return out


def is_revision(before: str | None, after: str | None, permitted: list[str]) -> bool:
    """True unless both sides parse and differ only in permitted bookkeeping fields (unparseable counts as a revision)."""
    old, new = parse_plan(before), parse_plan(after)
    if old is None or new is None:
        return True
    return strip_permitted(old, permitted) != strip_permitted(new, permitted)


def permitted_fields(root: Path) -> list[str]:
    data = yaml.safe_load((root / SCOPE_CONTRACT).read_text(encoding="utf-8"))
    return list(data["sanction_rows"]["implementing_plan_bookkeeping"]["permitted_field_edits"])


def bound_personas(root: Path) -> set[str]:
    data = yaml.safe_load((root / PERSONAS_CONTRACT).read_text(encoding="utf-8"))
    rows = data.get("personas") or []
    return {
        str(r["persona"])
        for r in rows
        if isinstance(r, dict)
        and r.get("kind") == "verdict"
        and (r.get("implementation") or {}).get("status") == "implemented"
    }


def _fetch_text(repo: str, path: str, ref: str, token: str | None) -> str | None:
    status, raw = resolve_pr.request(
        "GET", f"/repos/{repo}/contents/{urllib.parse.quote(path)}?ref={ref}", token, accept="application/vnd.github.raw+json"
    )
    if status != 200:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _persona_set(klass: str) -> set[str]:
    return {p for p, c in merge_checks.PERSONA_CLASSES.items() if c == klass}


def plan_files(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        f
        for f in files
        if PLAN_PATH.fullmatch(str(f.get("filename"))) and f.get("status") in ("added", "modified", "renamed", "changed")
    ]


def fixture_paths(files: list[dict[str, Any]], unknown: bool) -> list[str]:
    """The added or modified .txt paths of a diff that touches only the fixture directory, sorted; else []."""
    if unknown or not files:
        return []
    if not all(p.startswith(FIXTURE_DIR) for p in path_set(files)):
        return []
    return sorted(
        str(f.get("filename"))
        for f in files
        if f.get("status") in ("added", "modified", "renamed", "changed") and str(f.get("filename")).endswith(".txt")
    )


def fixture_routes(files: list[dict[str, Any]], unknown: bool, root: Path = ROOT) -> list[str]:
    """The index's fixture_kind personas when the diff is fixture-only with a .txt to read, else []."""
    return execute.fixture_personas(root) if fixture_paths(files, unknown) else []


def fallback_drill(files: list[dict[str, Any]], unknown: bool) -> bool:
    """True only for a fixture-only diff that adds or modifies the drill marker."""
    if not fixture_paths(files, unknown):
        return False
    return any(f.get("filename") == DRILL_PATH and f.get("status") in ("added", "modified") for f in files)


def route(
    files: list[dict[str, Any]],
    unknown: bool,
    draft: bool,
    repo: str,
    head_sha: str,
    merge_base: str,
    token: str | None,
    root: Path = ROOT,
) -> list[str]:
    paths = path_set(files)
    sets: set[str] = set()
    if unknown:
        sets = _persona_set("plan") | _persona_set("code")
    else:
        klass = merge_checks.persona_class(paths)
        sets = _persona_set(klass)
        plans = plan_files(files)
        permitted = permitted_fields(root)

        def revised(item: dict[str, Any]) -> bool:
            if item.get("status") != "modified":
                return True
            name = str(item["filename"])
            return is_revision(_fetch_text(repo, name, merge_base, token), _fetch_text(repo, name, head_sha, token), permitted)

        if klass == "code" and any(revised(f) for f in plans):
            sets |= _persona_set("plan")
        if klass == "plan" and plans and len(plans) == len(files) and not any(revised(f) for f in plans):
            sets |= _persona_set("code")
    fixtures = fixture_routes(files, unknown, root)
    if fixtures:
        return fixtures
    return sorted(sets & bound_personas(root))


def code_personas() -> set[str]:
    """The code-class personas, from merge_checks; these are the ones the CI upstream routes."""
    return _persona_set("code")


def _event() -> dict[str, Any]:
    target = os.environ.get("GITHUB_EVENT_PATH")
    if not target:
        return {}
    try:
        with open(target, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def advisory_state(persona: str, root: Path) -> tuple[str, str]:
    """(enabled or disabled or bad, reason) for gates.<persona>.advisory_runs; an absent row reads enabled."""
    try:
        text = (root / CONFIG).read_text(encoding="utf-8")
    except OSError:
        return "bad", "the configuration is unreadable"
    return merge_checks.advisory_runs(text, persona)


def _existing_verdict(repo: str, token: str | None, head_sha: str, persona: str, app: int, every: bool = False) -> bool:
    return _verdict_title(repo, token, head_sha, persona, app, every) is not None


def _verdict_title(repo: str, token: str | None, head_sha: str, persona: str, app: int, every: bool = False) -> str | None:
    """The title of the persona's newest App check on this head when it is a verdict; with every, of any that is one."""
    name = merge_checks.persona_check_name(persona)
    checks = "&filter=all" if every else ""
    page = 1
    while page <= 10:
        query = f"check_name={urllib.parse.quote(name, safe='')}{checks}&per_page=100&page={page}"
        listed = resolve_pr.get_json(f"/repos/{repo}/commits/{head_sha}/check-runs?{query}", token)
        rows = listed.get("check_runs") if isinstance(listed, dict) else None
        if not isinstance(rows, list):
            raise RuntimeError("check_runs is not a list")
        for row in rows:
            if not isinstance(row, dict) or row.get("name") != name or (row.get("app") or {}).get("id") != app:
                continue
            title = str((row.get("output") or {}).get("title") or "")
            if title.startswith(VERDICT_TITLE):
                return title
        if len(rows) < 100:
            return None
        page += 1
    return None


def _gate_routes(
    routes: list[str], root: Path, repo: str, token: str | None, head_sha: str, ran: frozenset[str] | None = None
) -> list[str]:
    kept: list[str] = []
    for persona in routes:
        state, reason = advisory_state(persona, root)
        if state == "disabled":
            print(f"PERSONA-VERDICT skip {persona}: advisory_runs disabled")
            continue
        if state == "bad":
            print(f"PERSONA-VERDICT skip {persona}: advisory_runs bad value ({reason})")
            continue
        if ran is not None and persona in ran:
            kept.append(persona)
            continue
        app: Any
        try:
            app = merge_checks.verdict_app_id((root / CONFIG).read_text(encoding="utf-8"))
        except OSError:
            app = "the configuration is unreadable"
        if not isinstance(app, int) or isinstance(app, bool):
            print(f"PERSONA-VERDICT note {persona}: re-run skip not applied, verdict app id unavailable")
            kept.append(persona)
            continue
        try:
            done = _existing_verdict(repo, token, head_sha, persona, app, ran is not None)
        except Exception:  # noqa: BLE001 - a failed read applies no skip
            print(f"PERSONA-VERDICT note {persona}: re-run skip not applied, the check-runs read failed")
            kept.append(persona)
            continue
        if done:
            print(f"PERSONA-VERDICT skip {persona}: this head already carries a verdict check")
            continue
        kept.append(persona)
    return kept


def filter_upstream(
    upstream: str | None,
    conclusion: str,
    routes: list[str],
    path: str,
    root: Path,
    repo: str,
    token: str | None,
    head_sha: str,
    ran: frozenset[str] | None = None,
) -> tuple[list[str], bool]:
    """Apply the upstream rules to route()'s result; returns (routes, fixture_allowed)."""
    code = code_personas()
    if upstream not in ("ci", "trigger"):
        print(f"PERSONA-VERDICT skip: undeclared upstream {path or 'none'}")
        return [], False
    if upstream == "trigger":
        fixtures = set(execute.fixture_personas(root))
        models = [r for r in routes if r not in code and r not in fixtures]
        passed = [r for r in routes if r not in code and r in fixtures]
        gated = set(_gate_routes(models, root, repo, token, head_sha, ran))
        return [r for r in routes if r in gated or r in passed], True
    if conclusion == "cancelled":
        print("PERSONA-VERDICT skip: the CI run was cancelled")
        return [], False
    kept = [r for r in routes if r in code]
    if routes and not kept:
        print("PERSONA-VERDICT skip: the CI upstream routes code-class personas only")
    return _gate_routes(kept, root, repo, token, head_sha, ran), False


def is_keyed(routes: list[str], upstream: str | None, root: Path) -> bool:
    if len(routes) == 2:
        keyed = merge_checks.TRIGGER_KEYED_PERSONAS
        return upstream == "trigger" and routes == sorted(set(routes)) and set(routes) == keyed and len(keyed) == 2
    if len(routes) != 1:
        return False
    if upstream == "trigger":
        return routes[0] in execute.fixture_personas(root) or routes[0] in merge_checks.TRIGGER_KEYED_PERSONAS
    return upstream == "ci" and routes[0] in code_personas()


def _gate_doc(
    repo: str, token: str | None, root: Path, head_sha: str, files: list[dict[str, Any]], unknown: bool, routes: list[str]
) -> dict[str, Any]:
    try:
        base_text: str | None = (root / CONFIG).read_text(encoding="utf-8")
    except OSError:
        return gate_check.inputs(None, None, None, routes)
    changed = None if unknown else path_set(files)
    head_text = _fetch_text(repo, CONFIG, head_sha, token) if changed is None or CONFIG in changed else None
    return gate_check.inputs(base_text, head_text, changed, routes)


def _override_gate(repo: str, token: str | None, root: Path, resolution: dict[str, Any]) -> dict[str, Any]:
    base_ref, head_sha = resolution.get("base_ref"), resolution.get("head_sha")
    if not base_ref or not head_sha:
        return {"applicable": [], "refusal": "the override resolution has no base or head"}
    try:
        files, unknown, merge_base = changed_files(repo, str(base_ref), str(head_sha), token)
        unfiltered = route(files, unknown, bool(resolution.get("draft")), repo, str(head_sha), merge_base, token)
    except (RuntimeError, OSError, ValueError) as exc:
        return {"applicable": [], "refusal": f"the override diff is unreadable: {type(exc).__name__}"}
    return _gate_doc(repo, token, root, str(head_sha), files, unknown, unfiltered)


def _judged_by_result(
    before: list[str], after: list[str], carried: list[dict[str, Any]], ran: frozenset[str]
) -> tuple[list[str], list[dict[str, Any]]]:
    """(routes, carried) where a persona that ran stays routed: its own result is posted, never a carried verdict."""
    return [r for r in before if r in after or r in ran], [c for c in carried if c["route"] not in ran]


def _unblock_ran(
    before: list[str],
    after: list[str],
    blocked: list[dict[str, str]],
    ran: frozenset[str],
    repo: str,
    token: str | None,
    head_sha: str,
    root: Path,
) -> tuple[list[str], list[dict[str, str]]]:
    """(routes, blocked) without a no_scout block on a critic that ran while the head's own check holds the scout's verdict.

    The re-run skip took the scout out of routes, so the coupling cannot see it. The scout's fingerprint was compared when the
    run was routed, before the critic ran, and is not compared again."""
    held: set[str] = set()
    if any(b["route"] in ran and b["reason"] == "no_scout" for b in blocked):
        app: Any = merge_checks.verdict_app_id((root / CONFIG).read_text(encoding="utf-8"))
        scout = critique_coupling.SCOUT
        title = _verdict_title(repo, token, head_sha, scout, app) if isinstance(app, int) else None
        if title and not title.startswith(VERDICT_TITLE + critique_coupling.BLOCK):
            held = {b["route"] for b in blocked} & ran
    return [r for r in before if r in after or r in held], [b for b in blocked if b["route"] not in held]


def work_out(resolution: dict[str, Any], repo: str, token: str | None, ran: frozenset[str] | None = None) -> None:
    """Write what applies to the resolved head under prepared/, before the personas run and again when results are posted.

    ran names the personas a result came back for; it is None before they run."""
    came_back = ran or frozenset()
    routes: list[str] = []
    plans: list[str] = []
    fixture = False
    drill = False
    paths: list[str] = []
    carried: list[dict[str, Any]] = []
    rescout_map: dict[str, str] = {}
    rescout_blocked: list[dict[str, str]] = []
    inputs: dict[str, Any] | None = None
    critic_keys: dict[str, str] | None = None
    gate: dict[str, Any] | None = None
    upstream: str | None = None
    main_root = Path(os.environ["GITHUB_WORKSPACE"]) / "main" if os.environ.get("GITHUB_WORKSPACE") else ROOT
    wr = _event().get("workflow_run")
    wr = wr if isinstance(wr, dict) else {}
    if resolution.get("resolved") and resolve_pr.is_trusted_plan(wr):
        resolve_pr.trusted_plan_reviewer().route_run(resolution, wr, repo, token)
        return
    if resolution.get("resolved") and not resolution.get("override"):
        path = str(wr.get("path") or "")
        upstream = UPSTREAM_PATHS.get(path)
        files, unknown, merge_base = changed_files(repo, resolution["base_ref"], resolution["head_sha"], token)
        routes = route(files, unknown, bool(resolution["draft"]), repo, resolution["head_sha"], merge_base, token)
        gate = _gate_doc(repo, token, main_root, resolution["head_sha"], files, unknown, routes)
        routes, fixture_ok = filter_upstream(
            upstream, str(wr.get("conclusion") or ""), routes, path, main_root, repo, token, resolution["head_sha"], ran
        )
        plans = [str(f["filename"]) for f in plan_files(files)]
        paths = fixture_paths(files, unknown)
        fixture = fixture_ok and bool(fixture_routes(files, unknown))
        drill = fixture and fallback_drill(files, unknown)
        decision = rescout.decide(repo, token, resolution, routes, plans, unknown, main_root)
        rescout_map, inputs = decision.rescout, decision.inputs
        routes, carried = _judged_by_result(routes, decision.routes, decision.carried, came_back)
        coupled, rescout_blocked = critique_coupling.decide(
            {"routes": routes, "plan_paths": plans, "carried": carried}, resolution, inputs, main_root, repo, token
        )
        routes, rescout_blocked = _unblock_ran(
            routes, coupled, rescout_blocked, came_back, repo, token, resolution["head_sha"], main_root
        )
        kept, passed, critic_keys = plan_critic_carry.decide(routes, plans, resolution, inputs, main_root, repo, token)
        routes, passed = _judged_by_result(routes, kept, passed, came_back)
        carried = [*carried, *passed]
    elif resolution.get("resolved"):
        gate = _override_gate(repo, token, main_root, resolution)
    ROUTES.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "routes": routes,
        "plan_paths": plans,
        "fixture_paths": paths,
        "carried": carried,
        "rescout": rescout_map,
        "rescout_blocked": rescout_blocked,
        **({"critic_keys": critic_keys} if critic_keys else {}),
    }
    ROUTES.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    if gate is not None:
        (ROUTES.parent / gate_check.GATE_FILE).write_text(json.dumps(gate, sort_keys=True), encoding="utf-8")
    if inputs is not None:
        (ROUTES.parent / PLAN_INPUTS).write_text(json.dumps(inputs, sort_keys=True), encoding="utf-8")
    print(f"PERSONA-VERDICT routes={len(routes)} {' '.join(routes)}".rstrip() + f" carried={len(carried)}")
    keyed = is_keyed(routes, upstream, main_root)
    resolve_pr.write_output(
        routes=str(len(routes)),
        fixture="true" if fixture else "false",
        fallback_drill="true" if drill else "false",
        keyed="true" if keyed else "false",
    )


def main(argv: list[str]) -> int:
    resolution = json.loads(resolve_pr.RESOLUTION.read_text(encoding="utf-8"))
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN")
    work_out(resolution, repo, token)
    if empty_run.nothing_to_post(Path.cwd(), _event(), repo, token):
        resolve_pr.write_output(nothing_to_post="true")
        print("PERSONA-VERDICT nothing to post: keyprep, post and wake are skipped")
    return 0
