"""scripts.personas.transcript_ingest_account: the accounting half of the sweep, over the same fakes."""

from __future__ import annotations

from scripts.personas import transcript_ingest_account as acct
from tests.personas.telemetry_send_fakes import NOW
from tests.personas.transcript_ingest_fakes import SHA, ingest, install, load, results_zip, write_cursor

MARKER = f"/repos/otl-labs/ontheloop/contents/{acct.CAPTURE_MARKER}?ref={SHA}"


def _run(github, rid: int, routes, **record) -> None:
    github.add_run(rid, **record)
    github.add_artifact(rid, results_zip(routes))


def test_status_tokens_end_delivered_red_or_counted(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    _run(
        github,
        801,
        {
            "r_ingested": "staged",
            "r_empty": "skipped no_events",
            "r_deferred": "skipped deferred",
            "r_refused": "skipped refused",
            "r_body": "skipped body_cap",
            "r_failed": "failed network",
            "r_garbage": "banana",
            "r_nokey": "staged",
        },
    )
    s3.add(801, "r_ingested")
    code, out = ingest(tmp_path, capsys)
    expected = {
        "r_ingested": "ingested",
        "r_empty": "nothing_owed",
        "r_deferred": "skipped_deferred",
        "r_refused": "skipped_refused",
        "r_body": "skipped_body_cap",
        "r_failed": "failed_network",
        "r_garbage": "status_unreadable",
        "r_nokey": "staged_missing",
    }
    for route, token in expected.items():
        assert f"end run=801 attempt=1 job=run route={route} outcome={token}" in out
    assert "account run=801 attempt=1 outcome=red staged=2" in out and code == 1
    assert [c["route"] for c in verb.calls] == ["r_ingested"]
    assert load(tmp_path)["runs"]["801"]["attempt"] == 1


def test_missing_status_reds_only_in_the_capture_era(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = install(monkeypatch)
    _run(github, 811, {"code_reviewer": None})
    github.markers[SHA] = 200
    code, out = ingest(tmp_path, capsys)
    assert "route=code_reviewer outcome=status_missing" in out and "outcome=red" in out and code == 1
    assert github.paths.count(MARKER) == 1
    github.markers[SHA] = 404
    (tmp_path / "cursor.json").unlink()
    _run(github, 812, {"code_reviewer": None})
    code, out = ingest(tmp_path, capsys)
    assert "account run=812 attempt=1 outcome=pre_capture" in out and "account run=811" in out


def test_marker_read_fault_holds_one_pass_then_reds(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = install(monkeypatch)
    _run(github, 821, {"code_reviewer": None})
    github.markers[SHA] = 500
    code, first = ingest(tmp_path, capsys)
    assert "account run=821 attempt=1 outcome=held" in first and code == 0
    assert "821" not in load(tmp_path)["runs"]
    code, second = ingest(tmp_path, capsys)
    assert "account run=821 attempt=1 outcome=unreadable" in second and code == 1


def test_accounting_is_capped_defers_runs_and_reds_late_ones(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    s3.add(900, "plan_critic", hours_ago=2)
    monkeypatch.setattr(acct, "GET_CAP", 3)
    for rid, hours in ((831, 25), (832, 5), (833, 4), (834, 3)):
        _run(github, rid, {"code_reviewer": "skipped no_events"}, hours_ago=hours)
    code, out = ingest(tmp_path, capsys)
    assert "account run=831 attempt=1 outcome=account_late" not in out
    assert "account run=831 attempt=1 outcome=accounted" in out
    assert "account run=833 attempt=1 outcome=deferred_run" in out and "account run=834 attempt=1 outcome=deferred_run" in out
    assert code == 0 and sorted(load(tmp_path)["runs"]) == ["831", "832"]
    monkeypatch.setattr(acct, "GET_CAP", 0)
    code, late = ingest(tmp_path, capsys)
    assert "account run=833 attempt=1 outcome=deferred_run" in late and code == 0
    github.add_run(835, hours_ago=25.5)
    code, red = ingest(tmp_path, capsys)
    assert "account run=835 attempt=1 outcome=account_late" in red and code == 1


def test_rate_limit_hold_stops_accounting_and_other_4xx_reds(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = install(monkeypatch)
    _run(github, 841, {"code_reviewer": "skipped no_events"}, hours_ago=6)
    _run(github, 842, {"code_reviewer": "skipped no_events"}, hours_ago=5)
    github.fail["/runs/841/artifacts"] = 403
    github.remaining = 0
    code, out = ingest(tmp_path, capsys)
    assert "account run=841 attempt=1 outcome=held" in out and "account run=842 attempt=1 outcome=deferred_run" in out
    assert code == 0
    github.remaining = 100
    _, again = ingest(tmp_path, capsys)
    assert "account run=841 attempt=1 outcome=unreadable" in again and "account run=842 attempt=1 outcome=accounted" in again


def test_a_key_staged_after_the_listing_is_deferred_not_missing(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    updated = (NOW).strftime("%Y-%m-%dT%H:%M:%SZ")
    _run(github, 851, {"code_reviewer": "staged"}, updated_at=updated)
    code, out = ingest(tmp_path, capsys)
    assert "account run=851 attempt=1 outcome=deferred_run" in out and "staged_missing" not in out and code == 0
    assert "851" not in load(tmp_path)["runs"] and verb.calls == []


def test_an_incomplete_s3_listing_defers_instead_of_reds_staged_missing(monkeypatch, tmp_path, capsys) -> None:
    from src.common.ducklake_telemetry_blobstore import BlobStoreUnavailableError

    github, s3, _ = install(monkeypatch)
    s3.fail = BlobStoreUnavailableError("x")
    _run(github, 861, {"code_reviewer": "staged"})
    _, out = ingest(tmp_path, capsys)
    assert "account run=861 attempt=1 outcome=deferred_run" in out and "staged_missing" not in out


def test_a_failed_repo_read_reds_and_admits_nothing(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = install(monkeypatch)
    _run(github, 871, {"code_reviewer": "skipped no_events"})
    github.fail_first.append(["/repos/otl-labs/ontheloop", True, 500, 5])
    code, out = ingest(tmp_path, capsys)
    assert "account repo=unreadable" in out and "account run=871" not in out and code == 1
    write_cursor(tmp_path / "cursor.json")


def test_every_ingested_route_ends_with_an_account_line(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    _run(github, 920, {"plan_critic": "staged"}, filter_hidden=True)
    s3.add(920, "plan_critic")
    code, out = ingest(tmp_path, capsys)
    assert "end run=920 attempt=1 job=run route=plan_critic outcome=ingested" in out
    assert "account run=920 attempt=1 outcome=accounted staged=1" in out and code == 0
    listings = [p for p in github.paths if "/workflows/" in p]
    assert listings and all("status=" not in p for p in listings)


def test_an_unfinished_run_is_skipped_then_reds_late(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = install(monkeypatch)
    github.add_run(930, hours_ago=2, status="in_progress")
    code, out = ingest(tmp_path, capsys)
    assert "account run=930" not in out and "930" not in load(tmp_path)["runs"] and code == 0
    github.runs.clear()
    github.add_run(930, hours_ago=25, status="in_progress")
    code, late = ingest(tmp_path, capsys)
    assert "account run=930 attempt=1 outcome=account_late" in late and code == 1
    assert "930" in load(tmp_path)["runs"]
    code, again = ingest(tmp_path, capsys)
    assert "account run=930" not in again
    github.runs[0]["status"] = "completed"
    _, done = ingest(tmp_path, capsys)
    assert "account run=930" not in done


def _entry(state: str, outcome: str) -> dict:
    return {"state": state, "outcome": outcome, "recorded_at": NOW.strftime("%Y-%m-%dT%H:%M:%SZ")}


def test_a_rerun_attempt_reading_an_earlier_attempt_artifact_is_not_staged_missing(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    _run(github, 1001, {"plan_critic": "staged"}, attempt=5)
    github.zips[github.artifacts[1001][0]["id"]] = results_zip({"plan_critic": "staged"}, attempt=4)
    s3.add(1001, "plan_critic", attempt=4)
    code, out = ingest(tmp_path, capsys)
    assert "end run=1001 attempt=4 job=run route=plan_critic outcome=ingested" in out
    assert "account run=1001 attempt=5 outcome=accounted staged=1" in out and "staged_missing" not in out and code == 0


def test_rerun_attempt_with_carried_over_status_is_not_red(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    _run(github, 1011, {"plan_critic": "staged"}, attempt=2)
    github.zips[github.artifacts[1011][0]["id"]] = results_zip({"plan_critic": "staged"}, attempt=1)
    s3.add(1011, "plan_critic", attempt=1)
    write_cursor(tmp_path / "cursor.json", keys={"1011/1/run/plan_critic": _entry("done", "ingested")})
    code, out = ingest(tmp_path, capsys)
    assert "end run=1011 attempt=1 job=run route=plan_critic outcome=ingested" in out
    assert "account run=1011 attempt=2 outcome=accounted staged=1" in out and code == 0


def test_two_same_name_artifacts_account_each_producing_attempt(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    github.add_run(1021, attempt=2)
    for produced in (1, 2, 1):
        github.add_artifact(1021, results_zip({"plan_critic": "staged"}, attempt=produced))
    s3.add(1021, "plan_critic", attempt=1)
    s3.add(1021, "plan_critic", attempt=2)
    done = {f"1021/{n}/run/plan_critic": _entry("done", "ingested") for n in (1, 2)}
    write_cursor(tmp_path / "cursor.json", keys=done)
    code, out = ingest(tmp_path, capsys)
    ends = [x for x in out.splitlines() if x.startswith("end run=1021")]
    assert sorted(ends) == [
        "end run=1021 attempt=1 job=run route=plan_critic outcome=ingested",
        "end run=1021 attempt=2 job=run route=plan_critic outcome=ingested",
    ]
    assert "account run=1021 attempt=2 outcome=accounted staged=2" in out and code == 0


def test_a_rerun_staged_route_with_no_key_still_reds_staged_missing(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    _run(github, 1031, {"plan_critic": "staged"}, attempt=5)
    github.zips[github.artifacts[1031][0]["id"]] = results_zip({"plan_critic": "staged"}, attempt=4)
    s3.add(1031, "plan_critic", attempt=3)
    code, out = ingest(tmp_path, capsys)
    assert "end run=1031 attempt=4 job=run route=plan_critic outcome=staged_missing" in out
    assert "account run=1031 attempt=5 outcome=red" in out and code == 1


def test_a_staged_route_without_a_readable_attempt_reds_attempt_unknown(monkeypatch, tmp_path, capsys) -> None:
    github, s3, _ = install(monkeypatch)
    _run(github, 1041, {"plan_critic": "staged"}, attempt=2)
    github.zips[github.artifacts[1041][0]["id"]] = results_zip({"plan_critic": "staged"}, attempt=None)
    s3.add(1041, "plan_critic", attempt=2)
    code, out = ingest(tmp_path, capsys)
    assert "end run=1041 attempt=2 job=run route=plan_critic outcome=attempt_unknown" in out
    assert "account run=1041 attempt=2 outcome=red" in out and code == 1
    for n, bad in enumerate((b"{not json", b'{"batches": []}', None, "disagree", 3)):
        rid = 1042 + n
        _run(github, rid, {"plan_critic": "staged"}, attempt=2)
        zid = github.artifacts[rid][0]["id"]
        if bad == "disagree":
            github.zips[zid] = results_zip({"plan_critic": "staged"}, attempt=[1, 2])
        elif isinstance(bad, int):
            github.zips[zid] = results_zip({"plan_critic": "staged"}, attempt=bad)
        else:
            members = {"plan_critic.json": b"{}", "transcript-plan_critic.status": b"staged"}
            if bad is not None:
                members["telemetry-plan_critic.json"] = bad
            from tests.personas.telemetry_send_fakes import make_zip

            github.zips[zid] = make_zip(members)
        s3.add(rid, "plan_critic", attempt=2)
    _, out = ingest(tmp_path, capsys)
    for n in range(5):
        assert f"end run={1042 + n} attempt=2 job=run route=plan_critic outcome=attempt_unknown" in out


def test_a_rerun_route_ends_its_producing_attempt_keys_recorded_outcome(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    verb.answers = {"r_held": (503, None), "r_bad": (422, {"error_type": "staged_invalid"})}
    for rid, route in ((1061, "r_held"), (1062, "r_bad")):
        _run(github, rid, {route: "staged", "skipper": "skipped no_events"}, attempt=3)
        github.zips[github.artifacts[rid][0]["id"]] = results_zip({route: "staged", "skipper": "skipped no_events"}, attempt=2)
        s3.add(rid, route, attempt=2)
    code, out = ingest(tmp_path, capsys)
    ends = [x for x in out.splitlines() if x.startswith("end run=106")]
    assert "end run=1061 attempt=2 job=run route=r_held outcome=held" in ends
    assert "end run=1062 attempt=2 job=run route=r_bad outcome=staged_invalid" in ends
    assert "end run=1061 attempt=2 job=run route=skipper outcome=nothing_owed" in ends
    assert not any("outcome=ingested" in x or "staged_missing" in x or "attempt=3" in x for x in ends)
    assert "account run=1061 attempt=3 outcome=accounted" in out and "account run=1062 attempt=3 outcome=red" in out
    assert code == 1
