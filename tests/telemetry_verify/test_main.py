"""The monitor and arrival commands: pinned grammar, exit contract, counts only (VP step 7)."""

from __future__ import annotations

import json
import logging
import re
import runpy
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from scripts.ops_portal.acceptance_lint import lint_acceptance_command
from scripts.telemetry_capture import read_route
from scripts.telemetry_verify import __main__ as cli
from scripts.telemetry_verify import monitor
from src.common.ducklake_reader_client import ReaderInvokeError

NOW = datetime(2026, 1, 20, 8, tzinfo=timezone.utc)
MONITOR_LINE = re.compile(
    r"MONITOR quiet_day=\d{4}-\d\d-\d\d window=\d{4}-\d\d-\d\d\.\.\d{4}-\d\d-\d\d roots=\d+ quiet=\d+ "
    r"skip_trees=\d+ trees_read=\d+ "
    r"tree_moved=\d+ tree_collision=\d+ tree_read_failed=\d+ not_read_budget=\d+ next_skip=\d+ run_level_days_unread=\d+ "
    r"day_level_unread=\d+ tree_too_large=\d+ sessions_not_compared=\d+ session_verb_failed=\d+ verb_skew=\d+ agree=\S+ "
    r"window_agree=\d+/\d+ orphan_days=\d+ orphan_quiescent=\d+/\d+ orphan_pending=\d+ orphan_undercount=\d+/\d+ "
    r"rootless_trees=\d+ conflicted_keys=\d+ silent=\S+ reader_calls=\d+ run_level_s=\d+ elapsed_s=\d+ max_call_s=\d+ "
    r"max_response_bytes=\d+ workers=\d+ litellm_quiet=\d+ litellm_read=\d+ litellm_sampled_out=\d+ "
    r"calls_over_10s=\d+ call_p95_s=\d+ alarms=\S+"
)


@pytest.fixture(autouse=True)
def _early_v4_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(read_route.CATALOG_ENV, read_route.DEFAULT_CATALOG)


@pytest.fixture(autouse=True)
def _own_logging_level() -> Iterator[None]:
    """The entry-point test ends with logging disabled for its whole process; later tests on the worker get theirs back."""
    previous = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    yield
    logging.disable(previous)


PLANTED = "PLANTED-body-7f3a https://planted-host.lambda-url.eu-west-2.on.aws"


class FakeReader:
    def __init__(self, roots: list[dict[str, Any]] | None = None, error: Exception | None = None) -> None:
        self.roots, self.error = roots or [], error

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return self.roots

    def describe(self) -> dict[str, Any]:
        return {}

    def current_state(self, table: str, **kw: Any) -> list[dict[str, Any]]:
        return []


class Portal:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.error = error

    def __call__(self, action: str, fields: dict[str, Any]) -> str:
        if self.error is not None:
            raise self.error
        self.calls.append((action, fields))
        return "rec-9000"


def _report(**kw: Any) -> monitor.MonitorReport:
    base: dict[str, Any] = {
        "quiet_day": "2026-01-19",
        "window": ("2025-12-22", "2026-01-18"),
        "roots": 5,
        "quiet": 3,
        "trees_read": 3,
        "compared_trees": 3,
        "agree": {"session_state_and_duration": [3, 3], "agent_run_token_rollup": [2, 2]},
        "window_agree": (3, 3),
        "orphan_days": 5,
        "orphan_child_rows": {"j1": 40},
        "orphan_independent_rows": {"j1": 12},
        "silent": {"harness_key_missing": (0, 3), "checkout_sha_missing": (2, 4)},
        "reader_calls": 90,
    }
    return monitor.MonitorReport(**{**base, **kw})


def _run(monkeypatch: pytest.MonkeyPatch, argv: list[str], report: Any, **kw: Any) -> int:
    def fake(*a: Any, **k: Any) -> monitor.MonitorReport:
        if isinstance(report, Exception):
            raise report
        return report

    monkeypatch.setattr(cli.monitor, "run_monitor", fake)
    return cli.main(argv, reader=kw.pop("reader", FakeReader()), now=NOW, **kw)


def test_monitor_command_prints_the_pinned_grammar_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    portal = Portal()
    assert _run(monkeypatch, ["monitor"], _report(orphan_quiescent={"j1": 2}), portal=portal) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1 and MONITOR_LINE.fullmatch(lines[0])
    assert "alarms=orphan_quiescent:j1" in lines[0] and "silent=harness_key_missing:0/3,checkout_sha_missing:2/4" in lines[0]
    assert [c[0] for c in portal.calls] == ["file"] and portal.calls[0][1]["source"] == "telemetry_verify"
    assert "checkout_sha_missing" not in json.dumps(portal.calls)
    assert _run(monkeypatch, ["monitor", "--no-alarms"], _report(), portal=Portal()) == 0
    assert "alarms=none" in capsys.readouterr().out and not portal.calls[1:]


def test_a_reader_error_prints_class_and_status_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    logging.getLogger("planted").warning(PLANTED)
    failing = ReaderInvokeError("named_read", 502, PLANTED, {"error": PLANTED})
    assert _run(monkeypatch, ["monitor"], failing) == 1
    out = capsys.readouterr()
    assert out.out.strip() == "MONITOR_STOP class=ReaderInvokeError" and "PLANTED" not in out.err + out.out
    portal = Portal(ReaderInvokeError("file", 503, PLANTED, None))
    assert _run(monkeypatch, ["monitor"], _report(orphan_quiescent={"j1": 1}), portal=portal) == 1
    printed = capsys.readouterr().out
    assert "ALARMS_FAILED class=ReaderInvokeError status=503" in printed and "PLANTED" not in printed
    refused = Portal(ConnectionError(PLANTED))
    assert _run(monkeypatch, ["monitor"], _report(orphan_quiescent={"j1": 1}), portal=refused) == 1
    assert "ALARMS_FAILED class=ConnectionError status=none" in capsys.readouterr().out


def test_assert_zero_needs_a_completed_run_and_a_denominator(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clean = _report()
    cls = "rederivation_mismatch:session_state_and_duration"
    assert _run(monkeypatch, ["monitor", "--assert-zero", cls], clean) == 0
    assert _run(monkeypatch, ["monitor", "--assert-zero", "rederivation_mismatch:agent_run_state_and_duration"], clean) == 2
    assert _run(monkeypatch, ["monitor", "--assert-zero", cls], _report(agree={"session_state_and_duration": [2, 3]})) == 2
    assert _run(monkeypatch, ["monitor", "--assert-zero", "orphan_undercount:j1"], clean) == 0
    assert _run(monkeypatch, ["monitor", "--assert-zero", "orphan_quiescent:j1"], _report(orphan_quiescent={"j1": 1})) == 2
    assert (
        _run(monkeypatch, ["monitor", "--assert-zero", "harness_key_missing"], _report(silent={"harness_key_missing": (0, 0)}))
        == 2
    )
    assert _run(monkeypatch, ["monitor", "--assert-zero", "monitor_coverage_incomplete"], clean) == 0
    assert _run(monkeypatch, ["monitor", "--assert-zero", "monitor_coverage_incomplete"], _report(quiet=0)) == 2
    assert _run(monkeypatch, ["monitor", "--assert-zero", cls], monitor.MonitorIncomplete("x")) == 2
    capsys.readouterr()


def test_acceptances_lint_as_decidable() -> None:
    classes = [
        "rederivation_mismatch:session_state_and_duration",
        "orphan_quiescent:parent_observation_id_join_observations_self_tree",
        "monitor_coverage_incomplete",
        "harness_key_missing",
    ]
    for cls in classes:
        command = cli.acceptance_for(cls)
        assert lint_acceptance_command(command, require_decidable=True) == (True, None)
        assert "--no-alarms" in command and f"--assert-zero {cls}" in command and not re.search(r"\d{4}-\d\d-\d\d", command)


def test_a_failed_filing_exits_1(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(monkeypatch, ["monitor"], _report(orphan_quiescent={"j1": 1}), portal=Portal(RuntimeError("x"))) == 1
    assert "ALARMS_FAILED class=RuntimeError" in capsys.readouterr().out


def test_arguments_are_validated(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(monkeypatch, ["monitor", "--quiet-day", "2025-11-01"], _report()) == 1
    assert _run(monkeypatch, ["monitor", "--quiet-day", "2026-01-20"], _report()) == 1
    assert "MONITOR_REFUSED" in capsys.readouterr().out
    for bad in (
        ["monitor", "--skip-trees", "-1"],
        ["monitor", "--quiet-day", "yesterday"],
    ):
        with pytest.raises(SystemExit):
            cli.parser().parse_args(bad)
    assert _run(monkeypatch, ["monitor", "--quiet-day", "2026-01-19", "--skip-trees", "2"], _report(skip_trees=2)) == 0


def test_the_entry_point_builds_its_own_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["monitor", "--quiet-day", "2026-01-19", "--no-alarms"]
    monkeypatch.setattr(read_route, "make_routed_reader", lambda *a, **k: FakeReader())
    assert cli.main(argv, now=NOW) in (0, 1)
    monkeypatch.setattr("sys.argv", ["telemetry_verify", *argv])
    with pytest.raises(SystemExit) as exited:
        runpy.run_module("scripts.telemetry_verify", run_name="__main__")
    assert exited.value.code in (0, 1)
    assert logging.root.manager.disable == logging.CRITICAL, "a late warning at interpreter exit would be printed"


def test_monitor_and_arrival_build_the_routed_reader(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[Any] = []
    monkeypatch.setattr(read_route, "make_routed_reader", lambda *a, **k: built.append((a, k)) or FakeReader())
    assert cli.main(["monitor", "--quiet-day", "2026-01-19", "--no-alarms"], now=NOW) == 0
    assert MONITOR_LINE.fullmatch(capsys.readouterr().out.strip())
    _arrival(monkeypatch, "green")
    assert cli.main(["arrival"], now=NOW) == 0
    assert capsys.readouterr().out.startswith("ARRIVAL status=green") and built == [((), {}), ((), {})]


def test_the_retired_completeness_command_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["completeness"])
    capsys.readouterr()
    command = cli.acceptance_for("harness_key_missing")
    assert "telemetry_verify monitor" in command and "completeness" not in command


def test_an_unresolved_catalog_prints_a_class_only_stop_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(read_route.CATALOG_ENV, "ducklake_ops")
    monkeypatch.setattr(read_route, "make_routed_reader", lambda: read_route.RoutedReader(FakeReader()))
    stops = {
        ("monitor", "--quiet-day", "2026-01-19"): "MONITOR_STOP class=TelemetryCatalogUnresolved",
    }
    for argv, line in stops.items():
        assert cli.main([*argv, "--no-alarms"], now=NOW) == 1
        assert cli.main([*argv, "--assert-zero", "x"], now=NOW) == 2
        out = capsys.readouterr().out
        assert out == f"{line}\n{line}\n" and "ducklake_ops" not in out and "Traceback" not in out


def _arrival(monkeypatch: pytest.MonkeyPatch, status: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(root: Path, reader: Any, now: datetime, **kw: Any) -> Any:
        calls.append({"now": now, "disabled": logging.root.manager.disable, **kw})
        return cli.session_presence.ArrivalResult(status=status, judged=2, missing=1 if status == "red" else 0)

    monkeypatch.setattr(cli.session_presence, "run", fake)
    return calls


@pytest.mark.parametrize(("status", "code"), [("green", 0), ("skipped", 0), ("red", 1), ("unreadable", 1)])
def test_arrival_command_exits_per_status_and_prints_the_arrival_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: str, code: int
) -> None:
    _arrival(monkeypatch, status)
    assert cli.main(["arrival"], reader=FakeReader(), now=NOW) == code
    assert capsys.readouterr().out.startswith(f"ARRIVAL status={status} judged=2")


def test_arrival_command_writes_the_junit_and_parses_its_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = _arrival(monkeypatch, "red")
    junit = tmp_path / "out.xml"
    argv = ["arrival", "--junit-xml", str(junit), "--as-of", "2026-01-10T12:00:00Z", "--no-lost-windows", "--repo", "o/r"]
    assert cli.main(argv, reader=FakeReader(), now=NOW) == 1
    assert junit.is_file() and "ArrivalMissing_" in junit.read_text(encoding="utf-8")
    assert calls[0]["now"] == datetime(2026, 1, 10, 12, tzinfo=timezone.utc)
    assert calls[0]["no_lost_windows"] is True and calls[0]["repo"] == "o/r"


def test_arrival_repo_defaults_to_the_environment_then_the_literal_slug(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _arrival(monkeypatch, "green")
    monkeypatch.setenv("GITHUB_REPOSITORY", "env/repo")
    cli.main(["arrival"], reader=FakeReader(), now=NOW)
    monkeypatch.delenv("GITHUB_REPOSITORY")
    cli.main(["arrival"], reader=FakeReader(), now=NOW)
    assert [c["repo"] for c in calls] == ["env/repo", "otl-labs/ontheloop"]
    assert calls[0]["no_lost_windows"] is False and calls[0]["now"] == NOW


def test_arrival_rejects_a_malformed_instant_and_keeps_logging_disabled(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["arrival", "--as-of", "yesterday"], reader=FakeReader(), now=NOW)
    assert "expected an ISO instant" in capsys.readouterr().err
    calls = _arrival(monkeypatch, "green")
    cli.main(["arrival"], reader=FakeReader(), now=NOW)
    assert calls[0]["disabled"] == logging.CRITICAL


def test_main_restores_the_logging_disable_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """rec-6491: a main() that leaves logging disabled silences every later test on the same worker."""
    logging.disable(logging.WARNING)
    during: list[int] = []

    def command(*a: Any, **k: Any) -> int:
        during.append(logging.root.manager.disable)
        raise RuntimeError("unhandled")

    calls = _arrival(monkeypatch, "green")
    assert cli.main(["arrival"], reader=FakeReader(), now=NOW) == 0
    assert calls[0]["disabled"] == logging.CRITICAL and logging.root.manager.disable == logging.WARNING
    monkeypatch.setattr(cli, "run_monitor_command", command)
    with pytest.raises(RuntimeError):
        cli.main(["monitor"], reader=FakeReader(), now=NOW)
    assert during == [logging.CRITICAL] and logging.root.manager.disable == logging.WARNING


def test_arrival_naive_as_of_is_utc_and_the_junit_directory_is_created(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _arrival(monkeypatch, "green")
    junit = tmp_path / "new" / "dir" / "out.xml"
    assert (
        cli.main(["arrival", "--junit-xml", str(junit), "--as-of", "2026-01-10T12:00:00"], reader=FakeReader(), now=NOW) == 0
    )
    assert junit.is_file() and calls[0]["now"] == datetime(2026, 1, 10, 12, tzinfo=timezone.utc)


def test_monitor_command_runs_two_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def recording(*a: Any, **k: Any) -> monitor.MonitorReport:
        seen.append(k)
        return _report()

    monkeypatch.setattr(cli.monitor, "run_monitor", recording)
    assert cli.main(["monitor", "--no-alarms"], reader=FakeReader(), now=NOW) == 0
    assert seen[0]["workers"] == cli.monitor_capacity.MONITOR_WORKERS == 2


def test_monitor_line_wires_each_new_field() -> None:
    report = _report(workers=2, litellm_quiet=5, litellm_read=4, litellm_sampled_out=1, calls_over_10s=3, call_p95_s=12)
    line = cli.monitor_line(report, {})
    for pair in (
        "workers=2",
        "litellm_quiet=5",
        "litellm_read=4",
        "litellm_sampled_out=1",
        "calls_over_10s=3",
        "call_p95_s=12",
    ):
        assert f" {pair} " in line
    assert MONITOR_LINE.fullmatch(line)


class OwnersReader(FakeReader):
    def __init__(self, status: str = "open", error: Exception | None = None, drop: str | None = None) -> None:
        super().__init__(error=error)
        self.status, self.drop = status, drop
        self.asked: list[str] = []

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        if verb != "recs_by_ids":
            return []
        ids = params["ids"].split(",")
        self.asked = ids
        text = " ".join(self._fields(ids))
        return [
            {"id": i, "status": self.status, "title": text, "context": "", "acceptance": ""} for i in ids if i != self.drop
        ]

    @staticmethod
    def _fields(ids: list[str]) -> list[str]:
        from scripts.checks.contracts import validate_telemetry_field_realization as realization
        from scripts.checks.contracts.validate_telemetry_field_realization import canonical_tables

        names: list[str] = []
        for table in canonical_tables():
            block = realization.load_contracts(Path(__file__).resolve().parents[2])[table]["realization"]
            for placement in ("unproduced", "retired"):
                for fields in (block.get(placement) or {}).values():
                    names.extend(fields)
        return names


def _live_owner_ids() -> list[str]:
    from scripts.checks.contracts import validate_telemetry_field_realization as realization

    return realization.owner_recs(realization.load_contracts(Path(__file__).resolve().parents[2]))


def test_owners_command_green_prints_the_owner_line(capsys: pytest.CaptureFixture[str]) -> None:
    reader, portal = OwnersReader(), Portal()
    assert cli.main(["owners"], reader=reader, now=NOW, portal=portal) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out == [f"OWNERS status=green examined={len(reader.asked)} findings=0"]
    assert reader.asked == _live_owner_ids() and not portal.calls


def test_owners_command_red_files_one_alarm(capsys: pytest.CaptureFixture[str]) -> None:
    portal = Portal()
    assert cli.main(["owners"], reader=OwnersReader(status="closed"), now=NOW, portal=portal) == 0
    out = capsys.readouterr().out
    assert "OWNERS status=red" in out and "OWNERS_FINDING telemetry_sessions.steps_total rec-4599" in out
    ((action, fields),) = portal.calls
    assert action == "file" and fields["source"] == "telemetry_verify"
    assert "finding_class=field_owner" in fields["context"] and fields["acceptance"] == cli.owners_acceptance()


def test_owners_command_no_alarms_red_exits_1() -> None:
    portal = Portal()
    assert cli.main(["owners", "--no-alarms"], reader=OwnersReader(drop="rec-4599"), now=NOW, portal=portal) == 1
    assert not portal.calls


def test_owners_command_reader_error_stops(capsys: pytest.CaptureFixture[str]) -> None:
    portal = Portal()
    for err in (ReaderInvokeError("named_read", 502, PLANTED, {"error": PLANTED}), OSError(PLANTED)):
        assert cli.main(["owners"], reader=OwnersReader(error=err), now=NOW, portal=portal) == 1
        out = capsys.readouterr().out.strip()
        assert out == f"OWNERS_STOP class={type(err).__name__}" and "PLANTED" not in out
    assert not portal.calls


def test_owners_assert_green_exits_0_only_when_green(capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["owners", "--no-alarms", "--assert-green"]
    assert cli.main(argv, reader=OwnersReader(), now=NOW) == 0
    assert cli.main(argv, reader=OwnersReader(status="closed"), now=NOW) == 2
    assert cli.main(argv, reader=OwnersReader(error=OSError("x")), now=NOW) == 2
    capsys.readouterr()


def test_owners_zero_owners_is_skipped_never_green(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli.realization, "owner_recs", lambda contracts: [])
    assert cli.main(["owners", "--assert-green"], reader=OwnersReader(), now=NOW) == 2
    assert capsys.readouterr().out.strip() == "OWNERS status=skipped examined=0 findings=0"


def test_owners_failed_filing_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    portal = Portal(RuntimeError("x"))
    assert cli.main(["owners"], reader=OwnersReader(status="closed"), now=NOW, portal=portal) == 1
    assert "ALARMS_FAILED class=RuntimeError" in capsys.readouterr().out


def test_owners_acceptance_lints_decidable() -> None:
    assert lint_acceptance_command(cli.owners_acceptance(), require_decidable=True) == (True, None)
    assert "--no-alarms" in cli.owners_acceptance() and "--assert-green" in cli.owners_acceptance()


def test_owners_builds_the_routed_reader(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    built: list[Any] = []
    monkeypatch.setattr(read_route, "make_routed_reader", lambda *a, **k: built.append((a, k)) or OwnersReader())
    assert cli.main(["owners", "--no-alarms"], now=NOW) == 0
    assert capsys.readouterr().out.startswith("OWNERS status=green") and built == [((), {})]
