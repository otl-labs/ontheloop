"""Static check for the scheduling port's register (rec-5970, Decision 297).

config/lambda/scheduled_workflow_dispatcher/schedules.yaml is the port's adapter-neutral input. Reads files only.
R1: each row's workflow exists, declares workflow_dispatch and has exactly one on.schedule entry equal to the row's cron.
R2: each row's aws_cron is the rendering of its cron. R3: ports.scheduling.adapter resolves to an implemented adapter of
the scheduling port. R4: a row's liveness_floor is absent or tight, and tight needs the eventbridge adapter.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import _port_registry
from scripts.paths import role_rel


def _register() -> str:
    return role_rel("schedules")


PORTS = "docs/contracts/ports.yaml"
SETTING = "ports.scheduling.adapter"
_DAYS = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")
_SIMPLE = re.compile(r"^(\*|\d+|\d+-\d+)$")
_STEP = re.compile(r"^\*/(\d+)$")
_NUMBER = re.compile(r"^\d+$")


def _step_field(field: str, whole: int, *, zero_based: bool) -> str:
    match = _STEP.match(field)
    if match is None:
        if _SIMPLE.match(field):
            return field
        raise ValueError(f"unsupported field {field!r}")
    if not zero_based:
        raise ValueError(f"{field!r} is not rendered in a 1-based field")
    step = int(match.group(1))
    if step == 0:
        raise ValueError(f"step of zero in {field!r}")
    return "0" if step >= whole else f"0/{step}"


def render_aws_cron(cron: str) -> str:
    """Render a five-field POSIX cron as the AWS six-field form; ValueError names the unsupported part."""
    parts = cron.split()
    if len(parts) != 5:
        raise ValueError(f"{cron!r} does not have five fields")
    minute, hour, dom, month, dow = parts
    minute = _step_field(minute, 60, zero_based=True)
    hour = _step_field(hour, 24, zero_based=True)
    dom = _step_field(dom, 0, zero_based=False)
    month = _step_field(month, 0, zero_based=False)
    if dow == "*":
        return f"cron({minute} {hour} {dom} {month} ? *)"
    if not _NUMBER.match(dow) or int(dow) > 7:
        raise ValueError(f"unsupported day-of-week {dow!r}")
    if dom != "*":
        raise ValueError("a day-of-week with a day-of-month is not rendered")
    return f"cron({minute} {hour} ? {month} {_DAYS[int(dow) % 7]} *)"


def _load_yaml(path: Path) -> tuple[Any, str | None]:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")), None
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        return None, f"{path.name}: unreadable ({type(exc).__name__})"


def _schedule_crons(doc: Any) -> tuple[list[Any], bool]:
    on = doc.get("on", doc.get(True)) if isinstance(doc, dict) else None
    if isinstance(on, str):
        on = {on: None}
    elif isinstance(on, list):
        on = dict.fromkeys(on)
    if not isinstance(on, dict):
        return [], False
    schedule = on.get("schedule")
    entries = schedule if isinstance(schedule, list) else []
    return [e.get("cron") if isinstance(e, dict) else None for e in entries], "workflow_dispatch" in on


def _row_findings(name: str, row: Any, root: Path) -> list[str]:
    if not isinstance(row, dict):
        return [f"register row {name}: not a mapping"]
    workflow = row.get("workflow")
    if not isinstance(workflow, str) or not workflow or "/" in workflow or ".." in workflow:
        return [f"register row {name}: workflow {workflow!r} is not a file name"]
    out: list[str] = []
    cron = row.get("cron")
    if not isinstance(cron, str):
        out.append(f"register row {name}: no cron")
    doc, error = _load_yaml(root / ".github" / "workflows" / workflow)
    if error:
        out.append(f"register row {name}: workflow {error}")
    else:
        crons, dispatchable = _schedule_crons(doc)
        if not dispatchable:
            out.append(f"register row {name}: {workflow} does not declare workflow_dispatch")
        if len(crons) != 1:
            out.append(f"register row {name}: {workflow} has {len(crons)} on.schedule entries, expected one")
        elif isinstance(cron, str) and crons[0] != cron:
            out.append(f"register row {name}: cron {cron!r} differs from {workflow} on.schedule {crons[0]!r}")
    if isinstance(cron, str):
        try:
            rendered = render_aws_cron(cron)
        except ValueError as exc:
            out.append(f"register row {name}: {exc}")
        else:
            if row.get("aws_cron") != rendered:
                out.append(f"register row {name}: aws_cron {row.get('aws_cron')!r} differs from the rendering {rendered!r}")
    return out


def _implemented_adapters(root: Path) -> tuple[set[str], str | None]:
    try:
        ports = _port_registry.load(root)["ports"]
    except (OSError, ValueError) as exc:
        return set(), f"{PORTS}: {exc}"
    for port in ports:
        if isinstance(port, dict) and port.get("id") == "scheduling":
            adapters = port.get("adapters") or []
            return {a["id"] for a in adapters if isinstance(a, dict) and a.get("status") == "implemented"}, None
    return set(), f"{PORTS}: no scheduling port"


def _adapter(root: Path) -> tuple[str | None, str | None]:
    from scripts.settings import SettingsError, load

    try:
        return str(load(root).get(SETTING).value), None
    except (SettingsError, OSError, yaml.YAMLError, KeyError, ValueError) as exc:
        return None, f"{SETTING}: not resolvable ({type(exc).__name__})"


@registry.register("validate_schedule_register", owner="platform")
def validate_schedule_register(failed: list[str], root: Path | None = None) -> None:
    """Append one failure per finding to `failed`."""
    print("\n=== Schedule register ===")
    base = root if root is not None else _common.ROOT
    findings: list[str] = []
    doc, error = _load_yaml(base / _register())
    rows = doc.get("schedules") if isinstance(doc, dict) else None
    if error or not isinstance(rows, dict):
        findings.append(error or f"{_register()}: schedules is not a mapping")
        rows = {}
    for name, row in rows.items():
        findings.extend(_row_findings(str(name), row, base))
    adapter, adapter_error = _adapter(base)
    implemented, ports_error = _implemented_adapters(base)
    if adapter_error:
        findings.append(adapter_error)
    elif ports_error:
        findings.append(ports_error)
    elif adapter not in implemented:
        findings.append(f"{SETTING}: {adapter!r} is not an implemented adapter of the scheduling port")
    for name, row in rows.items():
        floor = row.get("liveness_floor") if isinstance(row, dict) else None
        if floor is None:
            continue
        if floor != "tight":
            findings.append(f"register row {name}: liveness_floor {floor!r} is not tight")
        elif adapter != "eventbridge":
            findings.append(f"register row {name}: liveness_floor tight needs {SETTING} eventbridge, found {adapter!r}")
    registry.examined(len(rows), unit="register rows")
    if findings:
        failed.append("Schedule register")
        for finding in findings:
            print(f"  FAIL: {finding}")
    else:
        print("  PASS")
