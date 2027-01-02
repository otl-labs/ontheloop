"""Forge-neutral required-checks predicate for the merge gate (rec-4080; Decision 234 cl.4).

verdict(required, runs, total_count) judges check names, conclusions and, for pinned names, the verdict title only: it
never names a pull request, does no I/O and never fetches. `required` is the set of required check names, or None when
the ruleset named none (unknown is never a pass). `runs` are the head's check runs as dicts (name, status, conclusion,
started_at, id, app slug, output title); `total_count` is the forge's count of runs, so a partial read is UNAVAILABLE.

The persona leg (T4.32 c5, Decision 264 cl.4-5) is the same kind of pure function: verdict_sources reads the
gates.<persona>.verdict_source rows from a config text, pr_class sorts a changed-path set into plan or code,
persona_class adds proof (every path a post-merge proof file, which no persona serves) and closing_list (every path a list),
persona_checks names the persona checks an actions row adds for that class, and switch_backs names the personas a
change returns from actions to in_session. No I/O, no pull request number.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import yaml

from ontheloop.paths import role_rel
from scripts.ops_portal import trailer_closure_gate

CLEAR = "CLEAR"
REFUSE = "REFUSE"
UNAVAILABLE = "UNAVAILABLE"
APP = "github-actions"
PERSONA_CLASSES = {
    "closing_list_reviewer": "closing_list",
    "code_reviewer": "code",
    "decision_scout": "plan",
    "plan_critic": "plan",
}
FINGERPRINT_PERSONAS = frozenset({"decision_scout"})
TRIGGER_KEYED_PERSONAS = frozenset({"decision_scout", "plan_critic"})
SOLO_KEYED_PERSONAS = frozenset({"closing_list_reviewer"})
# No gates row yet: the gates of main and of older checkouts refuse a row that names a persona their code does not know.
ROWLESS_PERSONAS = frozenset({"closing_list_reviewer"})
CLOSING_LIST_RE = re.compile(r"docs/plans/closing-lists/(\d{4}-\d{2}-\d{2})[.]yaml", re.ASCII)
SOURCES = ("in_session", "actions")
ADVISORY_STATES = ("enabled", "disabled")
VERDICT_APP_ROW = "gates.verdict_app.app_id"
GATE_CHECK = "persona-verdict-gate"
VERDICT_TITLE = "verdict "
AGENT_USER_ROW = "gates.agent_user.id"
_ROW_ID = re.compile(r"^gates\.([A-Za-z0-9_]+)\.verdict_source$")


@dataclass(frozen=True)
class Verdict:
    kind: str
    reasons: tuple[str, ...] = ()


def _slug(run: Mapping[str, object]) -> object:
    app = run.get("app")
    return app.get("slug") if isinstance(app, Mapping) else None


def _newest_key(run: Mapping[str, object]) -> tuple[int, str, int]:
    started = run.get("started_at")
    run_id = run.get("id")
    ident = run_id if isinstance(run_id, int) and not isinstance(run_id, bool) else 0
    if isinstance(started, str) and started:
        return (0, started, ident)
    return (1, "", ident)


def _title(run: Mapping[str, object]) -> str:
    output = run.get("output")
    title = output.get("title") if isinstance(output, Mapping) else None
    return title if isinstance(title, str) else ""


def standing(runs: Iterable[Mapping[str, object]]) -> Mapping[str, object] | None:
    """The run that decides one persona's check on one head: the newest, unless a failing verdict still stands.

    Only a titled success that is not itself a verdict (the operator's override) clears a failing verdict; a later verdict
    on the same head never does.
    """
    ordered = sorted(runs, key=_newest_key)
    held: Mapping[str, object] | None = None
    for run in ordered:
        title = _title(run)
        judged = title.startswith(VERDICT_TITLE)
        if judged and run.get("conclusion") == "failure":
            held = run
        elif title and not judged and run.get("status") == "completed" and run.get("conclusion") == "success":
            held = None
    return held or (ordered[-1] if ordered else None)


def _state(run: Mapping[str, object]) -> str | None:
    if run.get("status") == "completed" and run.get("conclusion") == "success":
        return None
    if run.get("status") != "completed":
        return f"is {run.get('status') or 'in an unknown state'}"
    return f"concluded {run.get('conclusion') or 'with no conclusion'}"


def _app_id(run: Mapping[str, object]) -> int | None:
    app = run.get("app")
    ident = app.get("id") if isinstance(app, Mapping) else None
    return ident if isinstance(ident, int) and not isinstance(ident, bool) else None


def verdict(
    required: Iterable[str] | None,
    runs: Iterable[Mapping[str, object]],
    total_count: int | None,
    *,
    pins: Mapping[str, int | None] | None = None,
) -> Verdict:
    names = sorted(set(required)) if required is not None else []
    if not names:
        return Verdict(UNAVAILABLE, ("no required status checks were found for main",))
    listed = list(runs)
    if total_count is None or total_count > len(listed):
        return Verdict(UNAVAILABLE, (f"partial check-run read ({len(listed)} of {total_count})",))
    reasons: list[str] = []
    for name in names:
        if pins is not None and name in pins:
            pin = pins[name]
            if pin is None:
                reasons.append(f"{name} has no verdict App: {VERDICT_APP_ROW} is empty on origin/main")
                continue
            mine = [r for r in listed if r.get("name") == name and _app_id(r) == pin]
            if not mine:
                reasons.append(f"{name} has no run by the verdict App (app id {pin})")
                continue
        else:
            mine = [r for r in listed if r.get("name") == name and _slug(r) == APP]
            if not mine:
                reasons.append(f"{name} has no {APP} run")
                continue
        newest = max(mine, key=_newest_key)
        decides = (standing(mine) or newest) if pins is not None and name in pins else newest
        problem = _state(decides)
        if problem is not None:
            held = "" if decides is newest else " on an earlier verdict of this head; a later run does not clear it"
            reasons.append(f"{name} {problem}{held}")
    return Verdict(REFUSE, tuple(reasons)) if reasons else Verdict(CLEAR)


def persona_check_name(persona: str) -> str:
    return f"persona-verdict/{persona}"


def verdict_sources(config_text: str) -> dict[str, str] | str:
    """Persona -> in_session or actions from a project-configuration.yaml text, or a reason string when unreadable."""
    try:
        data = yaml.safe_load(config_text)
    except yaml.YAMLError as exc:
        return "the configuration does not parse: " + (str(exc).splitlines() or ["unreadable"])[0]
    settings = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(settings, list):
        return "the configuration has no settings list"
    rows: dict[str, list[object]] = {}
    for row in settings:
        match = _ROW_ID.match(str(row.get("id"))) if isinstance(row, dict) else None
        if match and isinstance(row, dict):
            rows.setdefault(match.group(1), []).append(row.get("defaults"))
    if not rows:
        return dict.fromkeys(PERSONA_CLASSES, "in_session")
    for persona in sorted(rows):
        if persona not in PERSONA_CLASSES:
            return f"gates.{persona}.verdict_source names no verdict persona"
        if len(rows[persona]) > 1:
            return f"gates.{persona}.verdict_source appears more than once"
    for persona in sorted(PERSONA_CLASSES.keys() - ROWLESS_PERSONAS):
        if persona not in rows:
            return f"gates.{persona}.verdict_source has no row"
    found: dict[str, str] = dict.fromkeys(ROWLESS_PERSONAS, "in_session")
    for persona, (defaults,) in sorted(rows.items()):
        local = defaults.get("local") if isinstance(defaults, dict) else None
        cloud = defaults.get("cloud") if isinstance(defaults, dict) else None
        if local not in SOURCES or cloud not in SOURCES:
            return f"gates.{persona}.verdict_source defaults are not in_session or actions"
        if local != cloud:
            return f"gates.{persona}.verdict_source defaults.local differs from defaults.cloud"
        found[persona] = str(local)
    return found


def pr_class(changed: Iterable[str] | None, plan_prefix: str | None = None) -> str:
    """plan when every path is under the project's plans folder; an empty or unread set is code.

    plan_prefix defaults to the plans role of the current project; a caller that holds a root passes that project's.
    """
    paths = set(changed) if changed else set()
    if not paths:
        return "code"
    prefix = plan_prefix if plan_prefix is not None else role_rel("plans")
    folder = prefix.rstrip("/") + "/"
    return "plan" if all(path.startswith(folder) for path in paths) else "code"


def persona_class(changed: Iterable[str] | None, plan_prefix: str | None = None) -> str:
    paths = set(changed) if changed else set()
    if paths and all(trailer_closure_gate.PROOF_PATH_RE.fullmatch(path) for path in paths):
        return "proof"
    if paths and all(CLOSING_LIST_RE.fullmatch(path) for path in paths):
        return "closing_list"
    return pr_class(paths, plan_prefix)


def persona_checks(sources: Mapping[str, str], klass: str) -> list[str]:
    return sorted(persona_check_name(p) for p, v in sources.items() if v == "actions" and PERSONA_CLASSES.get(p) == klass)


def switch_backs(base_sources: Mapping[str, str], head_sources: Mapping[str, str]) -> list[str]:
    return sorted(p for p, v in base_sources.items() if v == "actions" and head_sources.get(p) == "in_session")


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def positive_int_row(config_text: str, row_id: str) -> int | None | str:
    """A gates row's id (a positive int), None (no row or null), or a reason string."""
    try:
        data = yaml.safe_load(config_text)
    except yaml.YAMLError as exc:
        return "the configuration does not parse: " + (str(exc).splitlines() or ["unreadable"])[0]
    settings = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(settings, list):
        return "the configuration has no settings list"
    rows = [r.get("defaults") for r in settings if isinstance(r, dict) and r.get("id") == row_id]
    if not rows:
        return None
    if len(rows) > 1:
        return f"{row_id} appears more than once"
    defaults = rows[0] if isinstance(rows[0], dict) else {}
    local, cloud = defaults.get("local"), defaults.get("cloud")
    if local != cloud or type(local) is not type(cloud):
        return f"{row_id} defaults.local differs from defaults.cloud"
    if local is None:
        return None
    if not _positive_int(local):
        return f"{row_id} is not a positive integer or null"
    return int(local)


def verdict_app_id(config_text: str) -> int | None | str:
    """The gates.verdict_app.app_id row's id (a positive int), None (no row or null), or a reason string."""
    return positive_int_row(config_text, VERDICT_APP_ROW)


def app_id_changed(base: int | None, head: int | None) -> bool:
    return base != head


def persona_pins(names: Iterable[str], app: int | None) -> dict[str, int | None]:
    persona_names = {persona_check_name(p) for p in PERSONA_CLASSES} | {GATE_CHECK}
    return {n: app for n in names if n in persona_names}


def advisory_runs(config_text: str, persona: str) -> tuple[str, str]:
    row_id = f"gates.{persona}.advisory_runs"
    try:
        data = yaml.safe_load(config_text)
    except yaml.YAMLError:
        return "bad", "the configuration is unreadable"
    settings = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(settings, list):
        return "bad", "the configuration has no settings list"
    rows = [r for r in settings if isinstance(r, dict) and r.get("id") == row_id]
    if not rows:
        return "enabled", ""
    if len(rows) > 1:
        return "bad", f"{row_id} appears more than once"
    defaults = rows[0].get("defaults")
    local = defaults.get("local") if isinstance(defaults, dict) else None
    cloud = defaults.get("cloud") if isinstance(defaults, dict) else None
    if local != cloud or type(local) is not str or local not in ADVISORY_STATES:
        return "bad", f"{row_id} defaults are not the same enabled or disabled string"
    return local, ""


def runs_switched_off(base_text: str, head_text: str) -> list[str]:
    """Personas whose advisory_runs row a change moves to anything but enabled: each would end or break the wait."""
    found = []
    for persona in sorted(PERSONA_CLASSES):
        head = advisory_runs(head_text, persona)[0]
        if head != "enabled" and head != advisory_runs(base_text, persona)[0]:
            found.append(persona)
    return found
