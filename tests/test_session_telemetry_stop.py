"""The four-hour telemetry stop (docs/contracts/telemetry-alarm-stop.yaml): its start, its end, and what a clone may do."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import paths
from scripts.session import telemetry_stop as stop

ROOT = Path(__file__).resolve().parents[1]
NAME = "agent-platform-telemetry-reader-errors"
T0 = datetime(2027, 1, 5, 9, 0, 0, tzinfo=timezone.utc)
RULES = stop.Rules(
    timedelta(hours=4), timedelta(minutes=30), timedelta(minutes=5), timedelta(hours=24), 5, T0 - timedelta(days=1)
)
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/telemetry-stop-release.yml").read_text(encoding="utf-8"))


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def rec(
    *fired: float, filed: float = 0, cause_to: float | None = None, rec_id: str = "rec-9001", status: str = "open"
) -> dict[str, Any]:
    context = f"alarm={NAME} function=reader times={','.join(stop._z(at(h)) for h in fired)}\nnotes"
    if cause_to is not None:
        context += f"\nROOT CAUSE: the reader ran out of memory, fixed in #1 (firings up to {stop._z(at(cause_to))})"
    return {"id": rec_id, "status": status, "context": context, "created_timestamp": at(filed).isoformat()}


def ids(
    rows: list[dict[str, Any]], now: float, on: Iterable[str] = (), released: dict[str, datetime] | None = None
) -> list[str]:
    return [s.subject for s in stop.stops(rows, set(on), released or {}, at(now), RULES)]


@pytest.fixture()
def clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(stop.paths, "role", lambda _name: tmp_path)
    return tmp_path


class Sources:
    """Injected reads that count their calls and can fail."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.data, self.down = rows, False
        self.given: dict[str, datetime] = {}
        self.calls: list[str] = []
        self.reads = stop.Reads(self._rows, self._on, self._released)

    def _rows(self) -> list[dict[str, Any]]:
        self.calls.append("rows")
        if self.down:
            raise RuntimeError("reader")
        return self.data

    def _on(self, _names: Any) -> set[str]:
        self.calls.append("on")
        return set()

    def _released(self, _subjects: set[str]) -> dict[str, datetime]:
        self.calls.append("released")
        return self.given


def test_work_stops_four_hours_after_an_alarm_rec_opens() -> None:
    rows = [rec(0, filed=0.5)]
    assert ids(rows, 4.4) == []
    assert ids(rows, 4.5) == ["rec-9001"]


@pytest.mark.parametrize(
    ("row", "on", "expected"),
    [
        (rec(0, cause_to=0), False, []),
        (rec(0, cause_to=0), True, ["rec-9001"]),
        (rec(0), False, ["rec-9001"]),
        (rec(0, status="closed"), True, []),
        ({**rec(0), "context": "no header"}, True, []),
    ],
    ids=["off-and-explained", "explained-but-still-on", "off-but-unexplained", "closed", "not-an-alarm-rec"],
)
def test_stop_ends_only_when_the_alarm_is_off_and_its_cause_is_recorded(
    row: dict[str, Any], on: bool, expected: list[str]
) -> None:
    assert ids([row], 9, on={NAME} if on else set()) == expected


def test_later_firing_needs_its_own_cause_and_restarts_the_clock() -> None:
    row = rec(0, 10, cause_to=0)
    assert ids([row], 13.9) == []
    assert ids([row], 14) == ["rec-9001"]


def test_firings_before_the_start_date_stop_nothing_unless_the_alarm_is_on() -> None:
    old = rec(-48, filed=-47)
    assert ids([old], 9) == []
    assert ids([old], -20.5, on={NAME}) == []
    assert ids([old], -20, on={NAME}) == ["rec-9001"]


def test_release_lasts_until_the_alarm_fires_again() -> None:
    released = {"rec-9001": at(0)}
    assert ids([rec(0)], 50, on={NAME}, released=released) == []
    assert ids([rec(0, 10)], 14, released=released) == ["rec-9001"]


@pytest.mark.parametrize("bad", ["", " extra", " rec-1=now", "; rm"])
def test_release_title_names_only_whole_entries(bad: str) -> None:
    title = f"{stop.TITLE} rec-9001={stop._z(at(0))}"
    assert stop.entries(title) == {"rec-9001": at(0)}
    assert stop.entries(title + bad) == ({} if bad else {"rec-9001": at(0)})


@pytest.mark.parametrize(
    ("conclusion", "state", "environment", "covered"),
    [
        ("success", "approved", "approved-text", True),
        ("success", "rejected", "approved-text", False),
        ("success", "approved", "tf-gated-apply", False),
        ("failure", "approved", "approved-text", False),
    ],
)
def test_release_needs_the_operators_recorded_approval(
    monkeypatch: pytest.MonkeyPatch, conclusion: str, state: str, environment: str, covered: bool
) -> None:
    run = {"id": 7, "conclusion": conclusion, "display_title": f"{stop.TITLE} rec-9001={stop._z(at(0))}"}
    entry = {"state": state, "environments": [{"name": environment}]}
    monkeypatch.setattr("scripts.roadmap.approved_text_github.approvals", lambda *_a: [entry])
    assert stop.read_released({"rec-9001"}, lambda: [run]) == ({"rec-9001": at(0)} if covered else {})


def test_clear_verdict_is_one_reader_call_and_is_reused(clone: Path) -> None:
    source = Sources([])
    assert stop.check(at(0), reads=source.reads, r=RULES) == []
    assert stop.check(at(0.4), reads=source.reads, r=RULES) == []
    assert source.calls == ["rows"]
    stop.check(at(0.5), reads=source.reads, r=RULES)
    assert source.calls == ["rows", "rows"]


def test_releases_are_read_only_when_work_would_stop(clone: Path) -> None:
    source = Sources([rec(0)])
    stop.check(at(1), reads=source.reads, r=RULES)
    assert source.calls == ["rows", "on"]
    assert [s.subject for s in stop.check(at(5), reads=source.reads, r=RULES)] == ["rec-9001"]
    assert source.calls[2:] == ["rows", "on", "released"]


def test_unreadable_sources_stop_work_after_four_hours_and_a_read_clears_them(clone: Path) -> None:
    source = Sources([])
    source.down = True
    assert stop.check(at(0), reads=source.reads, r=RULES) == []
    assert stop.check(at(3.9), reads=source.reads, r=RULES) == []
    assert [s.subject for s in stop.check(at(4), reads=source.reads, r=RULES)] == [stop.READS]
    source.given = {stop.READS: at(20)}
    assert stop.check(at(5), reads=source.reads, r=RULES) == []
    source.given, source.down = {}, False
    assert stop.check(at(6), reads=source.reads, r=RULES) == []
    source.down = True
    assert stop.check(at(7), reads=source.reads, r=RULES) == []


def test_unreadable_source_keeps_a_stop_that_was_on(clone: Path) -> None:
    source = Sources([rec(0)])
    assert stop.check(at(4), reads=source.reads, r=RULES)
    source.down = True
    assert [s.subject for s in stop.check(at(5), reads=source.reads, r=RULES)] == ["rec-9001"]


def test_repair_is_written_on_the_rec_before_it_lets_this_clone_work(clone: Path) -> None:
    held = stop.stops([rec(0)], set(), {}, at(5), RULES)
    written: list[tuple[str, str]] = []
    assert not stop.repairing(at(5), held)
    with pytest.raises(OSError, match="writer"):
        stop.declare_repair("rec-9001", at(5), held, set(), RULES, write=lambda *_a: (_ for _ in ()).throw(OSError("writer")))
    assert not stop.repairing(at(5), held)
    stop.declare_repair("rec-9001", at(5), held, set(), RULES, write=lambda *a: written.append(a))
    assert written[0][0] == "rec-9001"
    assert stop.repairing(at(28), held)
    assert not stop.repairing(at(29), held)


def test_repair_is_declared_in_the_thread_while_the_recs_cannot_be_read(clone: Path) -> None:
    source = Sources([rec(0)])
    held = stop.check(at(4), reads=source.reads, r=RULES)
    never = lambda *_a: pytest.fail("no rec can be written")  # noqa: E731
    with pytest.raises(SystemExit):
        stop.declare_repair(stop.READS, at(4), held, set(), RULES, write=never)
    source.down = True
    held = stop.check(at(5), reads=source.reads, r=RULES)
    assert "in this thread" in stop.declare_repair(stop.READS, at(5), held, set(), RULES, write=never)
    assert stop.repairing(at(28), held)
    assert not stop.repairing(at(29), held)
    source.down = False
    held = stop.check(at(6), reads=source.reads, r=RULES)
    assert [s.subject for s in held] == ["rec-9001"]
    assert not stop.repairing(at(6), held)


def test_repair_covers_a_red_on_main_and_nothing_else(clone: Path) -> None:
    held = stop.stops([rec(0)], set(), {}, at(5), RULES)
    with pytest.raises(SystemExit):
        stop.declare_repair("rec-7", at(5), held, {"rec-8"}, RULES, write=lambda *_a: None)
    stop.declare_repair("rec-8", at(5), held, {"rec-8"}, RULES, write=lambda *_a: None)
    assert stop.repairing(at(6), held)


def test_cause_covers_the_firings_listed_when_it_was_written() -> None:
    row = rec(0, 2)
    line = stop.record_cause("rec-9001", "the reader ran out of memory;\nfixed in #1", [row], write=lambda *_a: None)
    row["context"] += f"\n{line}"
    assert ids([row], 9) == []
    with pytest.raises(SystemExit):
        stop.record_cause("rec-9001", "unknown", [row], write=lambda *_a: None)
    with pytest.raises(SystemExit):
        stop.record_cause("rec-1", "the reader ran out of memory", [row], write=lambda *_a: None)


def test_one_release_run_covers_every_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    held = stop.stops([rec(0), rec(1, rec_id="rec-9002")], set(), {}, at(9), RULES)
    listed: list[dict[str, Any]] = []
    sent: list[dict[str, Any]] = []

    def post(url: str, _tok: str | None, body: dict[str, Any], _timeout: float) -> dict[str, Any]:
        assert url.endswith(f"/actions/workflows/{stop.WORKFLOW}/dispatches")
        assert (body["ref"], body["return_run_details"]) == ("main", True)
        sent.append(body)
        title = f"{stop.TITLE} {body['inputs']['stops']}"
        listed.append({"status": "waiting", "display_title": title, "html_url": "https://example.invalid/7"})
        return {"workflow_run_id": 7}

    monkeypatch.setattr("scripts.roadmap.approved_text_github.http_post", post)
    state, url = stop.release(held, at(9), RULES, runs=lambda: listed)
    assert (state, url.rsplit("/", 2)[-2:]) == ("opened", ["runs", "7"])
    assert stop.release(held, at(9), RULES, runs=lambda: listed) == ("already_open", "https://example.invalid/7")
    assert len(sent) == 1
    pattern = re.search(r"=~ (\^\S.*\$) \]\]", WORKFLOW["jobs"]["render"]["steps"][-1]["run"])
    assert pattern is not None
    assert re.fullmatch(pattern.group(1).replace("\\ ", " "), sent[0]["inputs"]["stops"])


def test_a_release_that_cannot_start_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    held = stop.stops([rec(0)], set(), {}, at(5), RULES)

    def down(_words: str) -> str:
        raise TimeoutError

    with pytest.raises(SystemExit, match=r"could not be started \(TimeoutError\)"):
        stop.release(held, at(5), RULES, runs=list, dispatch=down)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git commit -m x", True),
        ("cd a && git -C b -c k=v push -u origin HEAD", True),
        ("git add . && git commit -qm 'a b'", True),
        ("sh -c 'git push'", True),
        ("(git commit -m x)", True),
        ("echo $(git push)", True),
        ("true | git commit -F -", True),
        ("X=1 git commit -m x", True),
        ("env X=1 git commit -m x", True),
        ("timeout 5 /usr/bin/git push", True),
        ("setsid git push", True),
        ("flock /tmp/lock git push", True),
        ("git --attr-source HEAD commit -m x", True),
        ("env X=1 git log", False),
        ("timeout 5 ls", False),
        ("git $VERB", False),
        ("bash commit_and_push.sh", False),
        ("git log --grep commit", False),
        ("git stash push", False),
        ("echo git push", False),
        ("bin/venv-python -m scripts.session.merge_pr --pr 1 --sha a", False),
    ],
)
def test_only_git_commit_and_push_count_as_shell_writes(command: str, expected: bool) -> None:
    assert stop.git_write(command) is expected


def test_release_workflow_waits_on_the_operators_environment_and_holds_no_credential() -> None:
    assert WORKFLOW["run-name"] == f"{stop.TITLE} ${{{{ inputs.stops }}}}"
    assert WORKFLOW["jobs"]["approve"]["environment"] == stop.ENVIRONMENT
    assert WORKFLOW["jobs"]["approve"]["needs"] == "render"
    assert "id-token" not in str(WORKFLOW["jobs"]) and "secrets." not in str(WORKFLOW["jobs"])


def test_contract_values_load() -> None:
    rules = stop.rules()
    assert rules.after == timedelta(hours=4)
    assert rules.recheck <= rules.clear_for <= timedelta(hours=1)
    assert rules.repair_for <= timedelta(hours=24)
    assert rules.per_release == 5


def test_the_human_approval_coupling_names_the_release_workflow() -> None:
    findings = yaml.safe_load(paths.role("port_build_status").read_text(encoding="utf-8"))["coupling_findings"]
    row = next(f for f in findings if f["id"] == "PC-21")
    assert stop.WORKFLOW in row["description"]


def test_live_reads_ask_the_reader_and_cloudwatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("scripts.rec_episode.find_recs", lambda source: [{"source": source}])
    assert stop.read_rows() == [{"source": stop.SOURCE}]
    asked: list[list[str]] = []

    def cli(args: list[str]) -> dict[str, Any]:
        asked.append(args)
        return {"MetricAlarms": [{"AlarmName": "a", "StateValue": "ALARM"}, {"AlarmName": "b", "StateValue": "OK"}]}

    monkeypatch.setattr("scripts.ci.telemetry_alarm_recs.aws_cli", cli)
    for profile in ("agent_platform", None):
        monkeypatch.setattr("scripts.aws_profile.resolve_aws_profile", lambda profile=profile: profile)
        assert stop.read_on(["a", "b"]) == {"a"}
    assert asked[0][:5] == ["cloudwatch", "describe-alarms", "--alarm-names", "a", "b"]
    assert asked[0][-2:] == ["--profile", "agent_platform"] and "--profile" not in asked[1]


def test_release_runs_are_those_of_this_workflow_on_main(monkeypatch: pytest.MonkeyPatch) -> None:
    path = f".github/workflows/{stop.WORKFLOW}"
    rows = [
        {"id": 1, "path": path, "head_branch": "main"},
        {"id": 2, "path": path, "head_branch": "topic"},
        {"id": 3, "path": ".github/workflows/other.yml", "head_branch": "main"},
    ]
    monkeypatch.setattr("scripts.roadmap.approved_text_github.http_get", lambda *_a: {"workflow_runs": rows})
    assert [r["id"] for r in stop._runs()] == [1]


def test_a_release_that_cannot_be_read_releases_nothing() -> None:
    def down(_subjects: set[str]) -> dict[str, datetime]:
        raise TimeoutError

    assert not stop._reads_released(at(0), stop.Reads(released=down))


def test_append_writes_a_line_on_an_open_rec_only(monkeypatch: pytest.MonkeyPatch) -> None:
    row = {"status": "open", "context": "first"}
    written: list[tuple[str, dict[str, str]]] = []

    class Reader:
        def named(self, _verb: str, **_kw: str) -> list[dict[str, str]]:
            return [row]

    monkeypatch.setattr("src.common.ducklake_reader_client.make_reader", Reader)
    monkeypatch.setattr("scripts.ops_data_portal.update_rec", lambda *a: written.append(a))
    stop._append("rec-9001", "second")
    assert written == [("rec-9001", {"context": "first\nsecond"})]
    row["status"] = "closed"
    with pytest.raises(SystemExit, match="closed"):
        stop._append("rec-9001", "third")
    assert len(written) == 1


def test_the_verbs_say_what_they_found(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    held = [stop.Stop("rec-9001", NAME, stop._z(at(0)), stop._z(at(4)))]
    found: list[stop.Stop] = []
    monkeypatch.setattr(stop, "check", lambda _now, **_kw: list(found))

    def say(*argv: str) -> tuple[int, str]:
        code = stop.main(list(argv))
        return code, capsys.readouterr().out

    assert say("status") == (0, "CLEAR\n")
    assert say("release") == (0, "CLEAR: nothing to release\n")
    found = held
    stop._save({"failing_since": stop._z(at(0))})
    assert say("status") == (1, f"STOPPED rec-9001\nUNREADABLE since {stop._z(at(0))}\n")
    monkeypatch.setattr(stop, "release", lambda *_a: ("opened", "https://example.invalid/7"))
    assert "Post one card" in say("release")[1]
    monkeypatch.setattr(stop, "release", lambda *_a: ("already_open", "https://example.invalid/7"))
    assert "post none" in say("release")[1]
    monkeypatch.setattr(stop, "read_rows", lambda: [rec(0)])
    monkeypatch.setattr(stop, "record_cause", lambda rec_id, text, rows: f"{rec_id} {text} {len(rows)}")
    assert say("cause", "rec-9001", "why") == (0, "rec-9001 why 1\n")
    monkeypatch.setattr("scripts.rec_episode.find_recs", lambda _source: [{"id": "rec-8"}])
    monkeypatch.setattr(stop, "declare_repair", lambda subject, _now, _held, reds, _r: f"{subject} {sorted(reds)}")
    assert say("repair", "rec-8") == (0, "rec-8 ['rec-8']\n")
    assert say("repair", stop.READS) == (0, "reads []\n")


def test_the_stop_message_names_each_stop_and_the_ways_back() -> None:
    said = stop.message(stop.stops([rec(0)], set(), {}, at(5), RULES))
    assert "rec-9001" in said and NAME in said
    assert all(f"telemetry_stop {verb}" in said for verb in ("release", "repair", "cause", "status"))
