"""The batch vehicle's alarm episodes (PLAN-batched-main-validate-vehicle): injected portal caller and rows, no network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ci import batch_alarm as ba
from scripts.ci import batch_range as br
from scripts.ops_portal.acceptance_lint import lint_acceptance_command, registered_probe
from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused

URL = "https://github.com/o/r/actions/runs/9"
CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "contracts" / "full-tier-range.yaml"


class Portal:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail

    def __call__(self, verb: str, payload: dict[str, Any]) -> Any:
        if self.fail:
            raise RuntimeError("portal down")
        self.calls.append((verb, payload))
        return "rec-9001"


def record(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "head": "h4",
        "prev": "h0",
        "range_status": "resolved",
        "commits": ["h1", "h2", "h3", "h4"],
        "prs": [],
        "last_green": "h0",
        "aborted": [],
        "oldest_uncovered": None,
        "oldest_uncovered_age_s": None,
        "alarm_fields": "readable",
    }
    return {**base, **over}


def run(rec: Any, portal: Portal, rows: list[dict[str, Any]] | None = None, result: str = "failure", **kw: Any) -> str:
    return ba.act(
        rec,
        main_validate_result=result,
        plans_only=kw.get("plans_only", "false"),
        run_attempt=kw.get("attempt", 1),
        run_url=URL,
        portal=portal,
        rows=rows if rows is not None else [],
    )


def open_rec(cls: str, context: str) -> dict[str, Any]:
    return {"id": "rec-9001", "source": ba.ALARM_SOURCE, "status": "open", "context": context}


def verbs(portal: Portal) -> list[str]:
    return [v for v, _ in portal.calls]


def test_aborted_files_once_then_updates_only_on_new_shas() -> None:
    p = Portal()
    run(record(aborted=["h1"]), p)
    assert verbs(p) == ["file"] and p.calls[0][1]["source"] == "full_tier_batch_alarm"
    ctx = p.calls[0][1]["context"]
    assert "class=batch_aborted" in ctx and p.calls[0][1]["acceptance"].endswith("--assert-covered h1")
    again = Portal()
    run(record(aborted=["h1"]), again, [open_rec("batch_aborted", ctx)])
    assert again.calls == []
    more = Portal()
    run(record(aborted=["h1", "h2"]), more, [open_rec("batch_aborted", ctx)])
    assert verbs(more) == ["update"] and "h2" in more.calls[0][1]["context"]
    assert more.calls[0][1]["acceptance"].endswith("--assert-covered h2")


def test_aborted_closes_once_covered_now() -> None:
    ctx = "class=batch_aborted aborted=h1 run=u"
    p = Portal()
    run(record(aborted=[]), p, [open_rec("batch_aborted", ctx)], result="failure")
    assert p.calls == []
    run(record(aborted=[]), p, [open_rec("batch_aborted", ctx)], result="success")
    assert verbs(p) == ["close"] and "h4" in p.calls[0][1]["resolution"]


def test_stale_files_then_closes_when_clear() -> None:
    p = Portal()
    run(record(oldest_uncovered="h1", oldest_uncovered_age_s=br.STALE_AFTER_S + 1), p)
    assert verbs(p) == ["file"] and p.calls[0][1]["acceptance"].endswith("--assert-fresh 6")
    ctx = p.calls[0][1]["context"]
    clear = Portal()
    run(record(oldest_uncovered="h1", oldest_uncovered_age_s=60), clear, [open_rec("last_green_stale", ctx)])
    assert verbs(clear) == ["close"]
    assert "freshness bound" in str(clear.calls[0][1]) and "passed full tier" not in str(clear.calls[0][1])
    covered = Portal()
    stale = record(oldest_uncovered="h1", oldest_uncovered_age_s=br.STALE_AFTER_S * 2)
    run(stale, covered, [open_rec("last_green_stale", ctx)], result="success")
    assert verbs(covered) == ["close"] and "passed full tier" in str(covered.calls[0][1])
    none_green = Portal()
    run(record(last_green=None), none_green)
    assert verbs(none_green) == ["file"]
    unresolved = Portal()
    run(record(last_green=None, range_status="unresolved"), unresolved)
    assert unresolved.calls == []
    held = Portal()
    run(
        record(range_status="unresolved", oldest_uncovered="h1", oldest_uncovered_age_s=60),
        held,
        [open_rec("last_green_stale", ctx)],
    )
    assert held.calls == []
    known_age = Portal()
    run(record(range_status="unresolved", oldest_uncovered="h1", oldest_uncovered_age_s=br.STALE_AFTER_S + 1), known_age)
    assert verbs(known_age) == ["file"]


def test_plans_only_success_after_red_closes_nothing() -> None:
    rows = [
        open_rec("batch_aborted", "class=batch_aborted aborted=h1 run=u"),
        open_rec("last_green_stale", "class=last_green_stale x"),
    ]
    p = Portal()
    rec = record(aborted=["h1"], oldest_uncovered="h1", oldest_uncovered_age_s=br.STALE_AFTER_S + 5)
    run(rec, p, rows, result="success", plans_only="true")
    assert "close" not in verbs(p)


def test_unreadable_alarm_fields_file_and_close_nothing(capsys: pytest.CaptureFixture) -> None:
    absent = record(aborted=["h1"], last_green=None)
    del absent["alarm_fields"]
    for rec in (absent, *(record(alarm_fields=v, aborted=["h1"], last_green=None) for v in ("unreadable", "partly"))):
        p = Portal()
        assert run(rec, p, [open_rec("batch_aborted", "class=batch_aborted aborted=h1")], result="success") == "noop"
        assert p.calls == [] and "unreadable" in capsys.readouterr().out


def test_rerun_attempt_neither_files_nor_closes() -> None:
    p = Portal()
    rec = record(oldest_uncovered="h1", oldest_uncovered_age_s=br.STALE_AFTER_S * 3, aborted=["h1"])
    assert run(rec, p, [open_rec("batch_aborted", "class=batch_aborted aborted=h1")], result="success", attempt=2) == "noop"
    assert p.calls == []


def test_own_run_cancelled_after_start_files_aborted() -> None:
    p = Portal()
    run(record(), p, result="cancelled")
    assert verbs(p) == ["file"] and "aborted=h4" in p.calls[0][1]["context"]


def test_missing_record_is_a_noop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = Portal()
    assert run(None, p) == "noop" and p.calls == []
    bad = tmp_path / "r.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("MAIN_VALIDATE_RESULT", "cancelled")
    assert ba.main(["--record", str(bad)]) == 0
    assert ba.main(["--record", str(tmp_path / "absent.json")]) == 0
    bad.write_text(json.dumps([1]), encoding="utf-8")
    assert ba.main(["--record", str(bad)]) == 0


def test_build_fields_pass_the_portal_write_gate() -> None:
    from tests.fixtures.portal_gate import assert_portal_gate_clean

    tokens = {"batch_aborted": "--assert-covered", "last_green_stale": "--assert-fresh"}
    assert set(tokens) == set(ba.batch_range.ALARM_CLASSES)
    for cls, token in tokens.items():
        accept = ba.acceptance_for(cls, "abc1234")
        assert accept.startswith(registered_probe(ba.ALARM_SOURCE, token))
        ok, why = lint_acceptance_command(accept, require_discrimination=True)
        assert ok, why
        fields = ba._fields(cls, f"class={cls} run={URL} {ba._WHY[cls]}", "abc1234")
        assert fields["automatable"] is False and fields["file"] == "scripts/ci/batch_range.py"
        assert_portal_gate_clean("ops_recommendations", fields, insert=True)


def test_alarm_source_literal_matches_contract() -> None:
    text = Path(ba.__file__).read_text(encoding="utf-8")
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    assert '"source": "full_tier_batch_alarm"' in text
    assert ba.ALARM_SOURCE == br.ALARM_SOURCE == contract["vehicle"]["alarms"]["source"] == "full_tier_batch_alarm"


def test_write_failure_propagates() -> None:
    with pytest.raises(RuntimeError):
        run(record(aborted=["h1"]), Portal(fail=True))


def test_refused_aborted_close_does_not_skip_the_stale_class() -> None:
    aborted = open_rec("batch_aborted", "class=batch_aborted aborted=h1 run=u")
    stale = {**open_rec("last_green_stale", "class=last_green_stale x"), "id": "rec-9002"}
    seen: list[str] = []

    def portal(verb: str, payload: dict[str, Any]) -> None:
        seen.append(f"{verb} {payload['id']}")
        if payload["id"] == "rec-9001":
            raise AcceptanceVerdictRefused("rec-9001: refused")

    with pytest.raises(AcceptanceVerdictRefused, match="batch_aborted: rec-9001"):
        ba.act(
            record(),
            main_validate_result="success",
            plans_only="false",
            run_attempt=1,
            run_url=URL,
            portal=portal,
            rows=[aborted, stale],
        )
    assert seen == ["close rec-9001", "close rec-9002"]


def test_classes_are_separate_episodes() -> None:
    p = Portal()
    rec = record(aborted=["h1"], oldest_uncovered="h1", oldest_uncovered_age_s=br.STALE_AFTER_S + 1)
    run(rec, p)
    classes = sorted(c["context"].split()[0] for _, c in p.calls)
    assert classes == ["class=batch_aborted", "class=last_green_stale"]
    only_stale = Portal()
    run(rec, only_stale, [open_rec("batch_aborted", f"class=batch_aborted aborted=h1 run={URL}")])
    assert [c["context"].split()[0] for _, c in only_stale.calls] == ["class=last_green_stale"]


def test_main_runs_both_halves_when_one_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    def half(name: str, fails: bool):
        def run_half(*args: Any, **kwargs: Any) -> str:
            ran.append(name)
            if fails:
                raise RuntimeError(name)
            return "none"

        return run_half

    monkeypatch.setattr(ba, "_read_census", lambda: None)
    for first, second, raised in ((True, False, "act"), (False, True, "unclosed"), (True, True, "act")):
        ran.clear()
        monkeypatch.setattr(ba, "act", half("act", first))
        monkeypatch.setattr(ba, "act_unclosed", half("unclosed", second))
        with pytest.raises(RuntimeError, match=raised):
            ba.main(["--record", str(tmp_path / "absent.json")])
        assert ran == ["act", "unclosed"]
