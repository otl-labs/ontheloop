"""scripts/ci/telemetry_alarm_recs.py records each telemetry alarm once per firing and prints no error text (rec-6855)."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.ops_governance.check_source_registry import check_source_registry
from scripts.ci import telemetry_alarm_recs as mod
from scripts.ops_portal.acceptance_lint import lint_acceptance_command
from scripts.paths import use_project
from tests.checks.iam_tf._ci_platform_role_iam import _hcl_statement_blocks, _parse_hcl_statement
from tests.fixtures.portal_gate import assert_portal_gate_clean
from tests.fixtures.project_root import make_fixture_project, with_own_roles
from tests.fixtures.source_registry import write_registry

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2027, 1, 10, 12, tzinfo=timezone.utc)
ERRORS, SLOW = "ducklake-telemetry-reader-errors", "ducklake-telemetry-reader-slow"
PREFIX = ["ducklake-telemetry-"]
PLANTED = "arn:aws:iam::" + "4" * 12 + ":role/x"


def _alarm(name: str, state: str = "OK", since: str = "2027-01-10T10:15:00Z") -> dict[str, Any]:
    metric = {"Dimensions": [{"Name": "FunctionName", "Value": "agent-platform-ducklake-telemetry-reader"}]}
    return {
        "AlarmName": name,
        "StateValue": state,
        "StateTransitionedTimestamp": since,
        "Metrics": [{"Id": "e", "MetricStat": {"Metric": metric}}, {"Id": "sum", "Expression": "e"}],
    }


class _World:
    """The alarms, their history and the rec store."""

    def __init__(self, alarms: list[dict[str, Any]], fired: dict[str, list[str]]) -> None:
        self.alarms, self.fired, self.refuse = alarms, fired, ""
        self.recs: list[dict[str, Any]] = []

    def aws(self, args: Any) -> dict[str, Any]:
        if args[1] == "describe-alarms":
            flag, value = args[2], args[3]
            match = (lambda n: n.startswith(value)) if flag == "--alarm-name-prefix" else (lambda n: n == value)
            return {"MetricAlarms": [a for a in self.alarms if match(a["AlarmName"])]}
        name = args[args.index("--alarm-name") + 1]
        states = [("ALARM", t) for t in self.fired.get(name, [])] + [("OK", "2027-01-10T10:15:00Z")]
        return {
            "AlarmHistoryItems": [
                {"Timestamp": t, "HistoryData": json.dumps({"newState": {"stateValue": s}})} for s, t in states
            ]
        }

    def portal(self, verb: str, fields: dict[str, Any]) -> str:
        if self.refuse and self.refuse in str(fields):
            raise RuntimeError(PLANTED)
        if verb == "file":
            self.recs.append({"id": f"rec-{len(self.recs) + 1}", **fields})
            return self.recs[-1]["id"]
        next(r for r in self.recs if r["id"] == fields["id"]).update(fields)
        return fields["id"]

    def run(self) -> int:
        return mod.record(PREFIX, ["ws-x"], NOW, self.aws, lambda: [dict(r) for r in self.recs], self.portal)

    def times(self) -> list[tuple[str, str]]:
        return [(m.group(1), m.group(3)) for r in self.recs if (m := mod._HEADER.search(r["context"]))]


def _workflow_step() -> dict[str, Any]:
    doc = yaml.safe_load((ROOT / ".github/workflows/telemetry-arrival.yml").read_text(encoding="utf-8"))
    (step,) = [s for s in doc["jobs"]["arrival"]["steps"] if "telemetry_alarm_recs" in str(s.get("run", ""))]
    return step


def test_every_telemetry_alarm_is_recorded() -> None:
    step = _workflow_step()
    assert step["if"] == "!cancelled()"
    words = shlex.split(step["run"].replace("\\\n", " "))
    prefixes = [words[i + 1] for i, w in enumerate(words) if w == "--name-prefix"]
    names: set[str] = set()
    for path in (ROOT / "terraform" / "personal").glob("*.tf"):
        text = path.read_text(encoding="utf-8")
        for block in re.findall(r'resource "aws_cloudwatch_metric_alarm" "[^"]+" \{(.*?)\n\}', text, re.DOTALL):
            names.update(re.findall(r'^\s*alarm_name\s*=\s*"([^"]+)"', block, re.MULTILINE))
    covered = {n for n in names if any(n.startswith(p) for p in prefixes)}
    assert covered == {n for n in names if "telemetry" in n} and len(covered) >= 20
    role = (ROOT / "terraform/personal/oidc_ci_roles.tf").read_text(encoding="utf-8")
    (grant,) = [s for b in _hcl_statement_blocks(role) if (s := _parse_hcl_statement(b)).sid == "TelemetryAlarmHistoryRead"]
    assert grant.actions == ["cloudwatch:DescribeAlarmHistory"]
    assert sorted(r.rsplit(":", 1)[1].rstrip("*") for r in grant.resources) == sorted(prefixes)


def test_each_firing_is_recorded_once_per_alarm(capsys: pytest.CaptureFixture[str]) -> None:
    world = _World([_alarm(ERRORS), _alarm(SLOW)], {ERRORS: ["2027-01-10T09:00:00Z"], SLOW: ["2027-01-10T09:30:00.5Z"]})
    assert world.run() == 0
    assert world.times() == [(ERRORS, "2027-01-10T09:00:00Z"), (SLOW, "2027-01-10T09:30:00Z")]
    assert capsys.readouterr().out.splitlines() == [
        f"TELEMETRY-ALARM alarm={ERRORS} action=file times=2027-01-10T09:00:00Z",
        f"TELEMETRY-ALARM alarm={SLOW} action=file times=2027-01-10T09:30:00Z",
        "TELEMETRY-ALARMS status=ok alarms=2 fired=2 failed=0",
    ]
    assert all(r["priority"] == "Critical" and r["tags"] == ["telemetry-alarm", "ws-x"] for r in world.recs)
    world.recs[0]["context"] += "\nROOT CAUSE: found by a session."
    before = [dict(r) for r in world.recs]
    assert world.run() == 0 and world.recs == before
    world.fired[ERRORS].append("2027-01-10T10:00:00Z")
    capsys.readouterr()
    assert world.run() == 0
    assert f"TELEMETRY-ALARM alarm={ERRORS} action=update times=2027-01-10T10:00:00Z" in capsys.readouterr().out.splitlines()
    assert world.times()[0] == (ERRORS, "2027-01-10T09:00:00Z,2027-01-10T10:00:00Z") and len(world.recs) == 2
    assert world.recs[0]["context"].endswith("ROOT CAUSE: found by a session.")


def test_an_open_rec_keeps_every_time_of_the_last_30_days() -> None:
    many = [f"2027-01-{d:02d}T{h:02d}:00:00Z" for d in range(1, 10) for h in range(0, 24, 3)]
    world = _World([_alarm(ERRORS)], {ERRORS: list(many)})
    assert world.run() == 0 and world.times() == [(ERRORS, ",".join(many))]
    old = "2026-12-01T00:00:00Z"
    world.recs[0]["context"] = world.recs[0]["context"].replace("times=", f"times={old},")
    world.fired[ERRORS].append("2027-01-10T10:00:00Z")
    assert world.run() == 0 and world.times() == [(ERRORS, ",".join([*many, "2027-01-10T10:00:00Z"]))]


def test_a_firing_after_the_close_files_a_new_rec_that_names_the_old_one() -> None:
    world = _World([_alarm(ERRORS)], {ERRORS: ["2027-01-10T09:00:00Z"]})
    world.run()
    world.recs[0]["status"] = "closed"
    assert world.run() == 0 and len(world.recs) == 1
    world.fired[ERRORS].append("2027-01-10T10:00:00Z")
    assert world.run() == 0
    assert (
        world.times()[1:] == [(ERRORS, "2027-01-10T10:00:00Z")]
        and "Earlier recs of this alarm: rec-1." in world.recs[1]["context"]
    )


def test_an_alarm_still_on_has_an_open_rec() -> None:
    world = _World([_alarm(ERRORS, "ALARM", "2026-12-01T00:00:00Z")], {})
    assert world.run() == 0 and world.times() == [(ERRORS, "2026-12-01T00:00:00Z")]
    assert world.run() == 0 and len(world.recs) == 1
    world.recs[0]["status"] = "closed"
    assert world.run() == 0 and [r["status"] for r in world.recs] == ["closed", "open"]


def test_a_failed_read_or_write_is_red_and_prints_no_error_text(capsys: pytest.CaptureFixture[str], monkeypatch: Any) -> None:
    world = _World([_alarm(ERRORS), _alarm(SLOW)], {ERRORS: ["2027-01-10T09:00:00Z"], SLOW: ["2027-01-10T09:30:00Z"]})
    world.refuse = ERRORS
    assert world.run() == 1 and [n for n, _ in world.times()] == [SLOW]
    out = capsys.readouterr().out
    assert (
        f"alarm={ERRORS} action=failed class=RuntimeError" in out
        and "status=failed" in out
        and "status=ok" not in out
        and PLANTED not in out
    )
    world.refuse = ""
    assert world.run() == 0 and [n for n, _ in world.times()] == [SLOW, ERRORS]
    assert mod.record(["none-"], [], NOW, world.aws, list, world.portal) == 1
    denied = f"An error occurred (AccessDenied) when calling the X operation: {PLANTED} is not authorized"
    for stderr, shown in ((denied, "AccessDenied"), (PLANTED, "exit_254")):

        def refused(*a: Any, e: str = stderr, **k: Any) -> Any:
            raise subprocess.CalledProcessError(254, a, "", e)

        monkeypatch.setattr(subprocess, "run", refused)
        capsys.readouterr()
        assert mod.record(PREFIX, [], NOW) == 1
        assert capsys.readouterr().out == f"TELEMETRY-ALARMS status=unreadable read=alarms class={shown}\n"

    def denied_history(args: Any) -> dict[str, Any]:
        if args[1] == "describe-alarm-history":
            raise mod.ReadFailed("AccessDenied")
        return world.aws(args)

    def no_store() -> list[dict[str, Any]]:
        raise RuntimeError(PLANTED)

    monkeypatch.undo()
    for aws, rows, shown in (
        (denied_history, list, "read=history class=AccessDenied"),
        (world.aws, no_store, "read=recs class=RuntimeError"),
    ):
        assert mod.record(PREFIX, [], NOW, aws, rows, world.portal) == 1
        assert capsys.readouterr().out == f"TELEMETRY-ALARMS status=unreadable {shown}\n"


def test_earlier_recs_are_named_newest_by_number() -> None:
    world = _World([_alarm(ERRORS)], {ERRORS: ["2027-01-10T09:00:00Z"]})
    world.run()
    old = {**world.recs[0], "status": "closed"}
    world.recs[:] = [{**old, "id": f"rec-{n}"} for n in (9998, 9999, 10000, 10001)]
    world.fired[ERRORS].append("2027-01-10T10:00:00Z")
    assert world.run() == 0
    assert "Earlier recs of this alarm: rec-9999, rec-10000, rec-10001." in world.recs[-1]["context"]


def test_only_the_last_14_days_are_read() -> None:
    world = _World([_alarm(ERRORS, since="2026-12-20T00:00:00Z"), _alarm(SLOW)], {SLOW: ["2027-01-09T09:00:00Z"]})
    asked: list[Any] = []

    def aws(args: Any) -> dict[str, Any]:
        asked.append(args)
        return world.aws(args)

    assert mod.record(PREFIX, [], NOW, aws, list, world.portal) == 0
    (history,) = [a for a in asked if a[1] == "describe-alarm-history"]
    assert history[history.index("--alarm-name") + 1] == SLOW
    assert history[history.index("--start-date") + 1] == "2026-12-27T12:00:00Z"


def test_a_filed_rec_passes_the_portal_gate() -> None:
    fields = mod.build_fields(
        ERRORS, "agent-platform-ducklake-telemetry-reader", ["2027-01-10T09:00:00Z"], ["rec-1"], ["ws-x"]
    )
    ok, why = lint_acceptance_command(fields["acceptance"], require_discrimination=True)
    assert ok, why
    assert_portal_gate_clean("ops_recommendations", fields, insert=True)
    assert "add a line here that starts with ROOT CAUSE:" in fields["context"]
    first = f"alarm={ERRORS} function=agent-platform-ducklake-telemetry-reader times=2027-01-10T09:00:00Z"
    assert fields["context"].splitlines()[0] == first and fields["source"] == mod.SOURCE


def test_the_source_check_reads_the_recorder(tmp_path: Path) -> None:
    root = with_own_roles(make_fixture_project(tmp_path))
    copy = root / mod.MODULE_FILE
    copy.parent.mkdir(parents=True)
    copy.write_text((ROOT / mod.MODULE_FILE).read_text(encoding="utf-8"), encoding="utf-8")
    for cid, verdict in ((mod.SOURCE, []), ("another-source", ["Source registry CI guard"])):
        row = {"canonical_id": cid, "description": "d", "signal_interpretation": "s", "added_date": "2026-01-01"}
        write_registry(root, [row])
        failed: list[str] = []
        with use_project(root):
            check_source_registry(failed)
        assert failed == verdict


def test_a_rec_is_settled_by_a_day_of_ok_and_a_written_root_cause() -> None:
    world = _World([_alarm(ERRORS)], {ERRORS: ["2027-01-10T09:00:00Z"]})
    world.run()

    def verdict(alarm: dict[str, Any]) -> int:
        world.alarms = [alarm]
        return mod.assert_settled(ERRORS, NOW, world.aws, lambda: world.recs)

    quiet = _alarm(ERRORS, "OK", "2027-01-09T11:00:00Z")
    assert verdict(quiet) == 1
    world.recs[0]["context"] += "\nROOT CAUSE: the reader ran out of memory; its size was raised."
    assert verdict(quiet) == 0
    assert verdict(_alarm(ERRORS, "OK", "2027-01-10T11:00:00Z")) == 1
    assert verdict(_alarm(ERRORS, "ALARM", "2027-01-01T11:00:00Z")) == 1
    assert verdict(_alarm(SLOW)) == 2
    world.recs.append({**world.recs[0], "id": "rec-10", "context": world.recs[0]["context"].split("\nROOT CAUSE")[0]})
    assert verdict(quiet) == 1
    world.recs.clear()
    assert verdict(quiet) == 2
