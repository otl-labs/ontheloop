"""scripts.personas.transcript_ingest: sweeps over a fake S3 staged store, a fake writer client and a fake GitHub API."""

from __future__ import annotations

from datetime import timedelta

import pytest

from scripts.personas import transcript_ingest as ti
from scripts.telemetry_capture.transport import CaptureUnavailable
from src.common.ducklake_telemetry_blobstore import BlobStoreAccessError, BlobStoreUnavailableError
from tests.personas.telemetry_send_fakes import NOW
from tests.personas.transcript_ingest_fakes import (
    SHA,
    VERB,
    ingest,
    install,
    key,
    load,
    results_zip,
    summary,
    write_cursor,
)


def _run_with(github, rid: int, routes: dict[str, str | None], **record) -> None:
    github.add_run(rid, **record)
    github.add_artifact(rid, results_zip(routes))


def test_staged_status_calls_the_writer_once_per_route(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    _run_with(github, 101, {"code_reviewer": "staged", "plan_critic": "staged"})
    s3.add(101, "code_reviewer")
    s3.add(101, "plan_critic")
    code, out = ingest(tmp_path, capsys)
    assert code == 0, out
    assert sorted(verb.calls, key=lambda c: c["route"]) == [
        {
            "action": VERB,
            "project_ref": "project",
            "component": "turn_capture",
            "run_id": "101",
            "run_attempt": 1,
            "job": "run",
            "route": route,
        }
        for route in ("code_reviewer", "plan_critic")
    ]
    assert "account run=101 attempt=1 outcome=accounted staged=2" in out
    assert "route=plan_critic outcome=ingested" in out
    ingest(tmp_path, capsys)
    assert len(verb.calls) == 2


def test_staged_key_is_ingested_after_its_artifact_expired(monkeypatch, tmp_path, capsys) -> None:
    from scripts.personas import telemetry_send as ts

    github, s3, verb = install(monkeypatch)
    github.add_run(102)
    github.add_artifact(102, results_zip({"code_reviewer": "staged"}), expired=True)
    github.jobs[102] = [{"name": "run", "steps": [{"name": ts.UPLOAD_NAME, "conclusion": "success"}]}]
    s3.add(102, "code_reviewer")
    code, out = ingest(tmp_path, capsys)
    assert len(verb.calls) == 1 and "outcome=ingested" in out
    assert "account run=102 attempt=1 outcome=expired_unseen" in out and code == 1


def test_key_ingested_before_its_run_is_accounted_ends_ingested(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    s3.add(103, "code_reviewer")
    _, first = ingest(tmp_path, capsys)
    assert "route=code_reviewer outcome=ingested" in first and len(verb.calls) == 1
    _run_with(github, 103, {"code_reviewer": "staged"})
    code, second = ingest(tmp_path, capsys)
    assert len(verb.calls) == 1 and code == 0
    assert "end run=103 attempt=1 job=run route=code_reviewer outcome=ingested" in second
    assert "account run=103 attempt=1 outcome=accounted staged=1" in second


@pytest.mark.parametrize(
    ("answer", "state", "token", "recorded"),
    [
        ((503, {"error_type": "occ_exhausted"}), "held", "held", False),
        ((503, {"error_type": "catalog_unavailable"}), "held", "held", False),
        ((503, {"error_type": "never_heard_of"}), "held", "held", False),
        ((429, {}), "held", "held", False),
        ((502, None), "held", "held", False),
        ((409, {"error_type": "project_unregistered"}), "held", "held", False),
        ((404, {"error_type": "staged_unreadable"}), "held", "held", False),
        (TimeoutError(), "held", "held", False),
        (OSError(), "held", "held", False),
        ((200, {"complete": False}), "held", "incomplete", False),
        ((200, {"ok": True}), "held", "incomplete", False),
        ((200, ["not", "an", "object"]), "held", "incomplete", False),
        ((403, {"error_type": "staging_disabled"}), "refused", "staging_disabled", False),
        ((403, {"error_type": "tenant_unresolved"}), "refused", "tenant_unresolved", False),
        ((400, {"error_type": "bad_request"}), "refused", "bad_request", False),
        ((409, {"error_type": "grain_conflict"}), "refused", "grain_conflict", False),
        ((422, {"error_type": "blob_not_verified"}), "refused", "blob_not_verified", False),
        ((500, {"error_type": "blob_store_access"}), "refused", "blob_store_access", False),
        ((422, {"error_type": "row_rule"}), "refused", "writer_other", False),
        ((413, {"error_type": "too_many_blobs"}), "refused", "writer_other", False),
        ((418, {"error_type": "teapot"}), "refused", "writer_other", False),
        ((413, {"error_type": "staged_too_large"}), "done", "staged_too_large", True),
        ((422, {"error_type": "staged_invalid", "reason": "mask_tripwire"}), "done", "staged_invalid", True),
    ],
)
def test_writer_errors_hold_or_record(monkeypatch, tmp_path, capsys, answer, state, token, recorded) -> None:
    _, s3, verb = install(monkeypatch)
    s3.add(104, "code_reviewer")
    verb.answers["code_reviewer"] = answer
    code, out = ingest(tmp_path, capsys)
    entry = load(tmp_path)["keys"]["104/1/run/code_reviewer"]
    assert (entry["state"], entry["outcome"]) == (state, token)
    assert f"route=code_reviewer outcome={token}" in out
    assert (code == 1) == (state != "held")
    assert recorded == (state == "done")
    verb.calls.clear()
    verb.answers["code_reviewer"] = (200, {"complete": True})
    _, again = ingest(tmp_path, capsys)
    assert (len(verb.calls) == 1) == (not recorded)
    assert load(tmp_path)["keys"]["104/1/run/code_reviewer"]["state"] == "done"


def test_refused_keys_are_offered_after_never_attempted_keys(monkeypatch, tmp_path, capsys) -> None:
    _, s3, verb = install(monkeypatch)
    s3.add(105, "code_reviewer", hours_ago=5)
    verb.answers["code_reviewer"] = (403, {"error_type": "staging_disabled"})
    ingest(tmp_path, capsys)
    s3.add(106, "plan_critic", hours_ago=1)
    verb.calls.clear()
    ingest(tmp_path, capsys)
    assert [c["route"] for c in verb.calls] == ["plan_critic", "code_reviewer"]


def test_held_key_reds_only_when_still_held_next_pass(monkeypatch, tmp_path, capsys) -> None:
    _, s3, verb = install(monkeypatch)
    s3.add(107, "code_reviewer")
    verb.answers["code_reviewer"] = (503, {"error_type": "occ_exhausted"})
    code, first = ingest(tmp_path, capsys)
    assert code == 0 and summary(first)["held"] == "1" and summary(first)["held_streak"] == "0"
    code, second = ingest(tmp_path, capsys)
    assert code == 1 and "route=code_reviewer outcome=held_streak" in second and summary(second)["held_streak"] == "1"
    verb.answers["code_reviewer"] = (200, {"complete": True})
    code, third = ingest(tmp_path, capsys)
    assert code == 0 and "outcome=ingested" in third


def test_run_read_faults_hold_one_pass_or_red_and_never_stop_delivery(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    _run_with(github, 201, {"code_reviewer": "staged"})
    s3.add(201, "code_reviewer")
    github.fail["/runs/201/artifacts"] = 503
    code, first = ingest(tmp_path, capsys)
    assert len(verb.calls) == 1 and "account run=201 attempt=1 outcome=held" in first and code == 0
    code, second = ingest(tmp_path, capsys)
    assert "account run=201 attempt=1 outcome=unreadable" in second and code == 1
    github.fail.clear()
    github.fail["/runs/202/artifacts"] = 404
    _run_with(github, 202, {"plan_critic": "staged"})
    _, third = ingest(tmp_path, capsys)
    assert "account run=202 attempt=1 outcome=unreadable" in third
    github.add_run(203, repository={"id": 99})
    _, fourth = ingest(tmp_path, capsys)
    assert "account run=203 attempt=1 outcome=foreign" in fourth
    github.add_run(204)
    github.add_artifact(204, b"not a zip")
    _, fifth = ingest(tmp_path, capsys)
    assert "account run=204 attempt=1 outcome=unreadable" in fifth


CANARY = "transcript-staging/persona-verdict/v1/0/1/run/fence-probe.json"


@pytest.mark.parametrize(
    ("probe", "fence"),
    [
        ("explicit_resource_deny", "pass"),
        ("readable", "fail"),
        ("access_denied_other", "fail"),
        ("no_such_key", "error"),
        ("error", "error"),
        ("something_else", "error"),
    ],
)
def test_fence_probe_passes_only_on_an_explicit_resource_policy_deny(monkeypatch, tmp_path, capsys, probe, fence) -> None:
    _, s3, _ = install(monkeypatch)
    s3.add(401, "code_reviewer", hours_ago=3)
    newest = s3.add(402, "code_reviewer", hours_ago=1)
    s3.probe = probe
    code, out = ingest(tmp_path, capsys)
    assert f"fence={fence}" in out and (code == 0) == (fence == "pass")
    assert summary(out)["fence_probe"] == (probe if probe != "something_else" else "other")
    assert s3.probes == [CANARY, newest]
    assert "403" not in out and "explicit deny" not in out


def test_fence_probe_ignores_the_canary_and_takes_the_newest_key_even_unparseable(monkeypatch, tmp_path, capsys) -> None:
    _, s3, _ = install(monkeypatch)
    s3.canary = "readable"
    s3.add(403, "code_reviewer", hours_ago=2)
    s3.keys.append(("transcript-staging/persona-verdict/v1/junk", NOW - timedelta(minutes=5)))
    _, out = ingest(tmp_path, capsys)
    assert "fence=pass" in out and summary(out)["fence_canary"] == "readable"
    assert s3.probes[-1] == "transcript-staging/persona-verdict/v1/junk"


def test_an_incomplete_listing_is_fence_error_and_probes_only_the_canary(monkeypatch, tmp_path, capsys) -> None:
    _, s3, _ = install(monkeypatch)
    s3.fail = BlobStoreUnavailableError("x")
    code, out = ingest(tmp_path, capsys)
    assert "fence=error" in out and code == 1 and s3.probes == [CANARY]


def test_a_complete_empty_listing_is_unprobed_and_not_red(monkeypatch, tmp_path, capsys) -> None:
    _, s3, _ = install(monkeypatch)
    code, out = ingest(tmp_path, capsys)
    assert code == 0 and "fence=unprobed" in out and summary(out)["unprobed_capture_era"] == "0"
    assert s3.probes == [CANARY]


def test_an_unprobed_fence_reds_when_the_pass_accounts_a_capture_era_run(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = install(monkeypatch)
    _run_with(github, 404, {"code_reviewer": None})
    github.markers[SHA] = 200
    code, out = ingest(tmp_path, capsys)
    assert code == 1 and "fence=unprobed" in out and summary(out)["unprobed_capture_era"] == "1"


def test_deferred_and_aging_keys(monkeypatch, tmp_path, capsys) -> None:
    _, s3, verb = install(monkeypatch)
    s3.add(301, "code_reviewer")
    s3.add(302, "plan_critic", hours_ago=24 * 6)
    monkeypatch.setattr(ti, "STOP_TAKING_S", 10_000.0)
    code, out = ingest(tmp_path, capsys)
    assert verb.calls == [] and summary(out)["deferred"] == "2" and summary(out)["aging"] == "1"
    assert "route=plan_critic outcome=aging" in out and code == 1
    assert load(tmp_path)["keys"]["301/1/run/code_reviewer"]["state"] == "deferred"
    monkeypatch.setattr(ti, "STOP_TAKING_S", 130.0)
    code, again = ingest(tmp_path, capsys)
    assert len(verb.calls) == 2 and summary(again)["deferred"] == "0" and code == 0


def test_expired_key_reds_once(monkeypatch, tmp_path, capsys) -> None:
    _, s3, verb = install(monkeypatch)
    write_cursor(
        tmp_path / "cursor.json",
        keys={
            "401/1/run/code_reviewer": {
                "state": "held",
                "outcome": "held",
                "last_modified": "2026-11-27T00:00:00Z",
                "first_seen": "2026-11-27T00:00:00Z",
                "recorded_at": "2026-11-27T00:00:00Z",
            }
        },
    )
    code, first = ingest(tmp_path, capsys)
    assert code == 1 and "end run=401 attempt=1 job=run route=code_reviewer outcome=expired" in first
    assert "401/1/run/code_reviewer" not in load(tmp_path)["keys"]
    code, second = ingest(tmp_path, capsys)
    assert code == 0 and "outcome=expired" not in second and verb.calls == []


def test_missing_cursor_reoffers_keys_and_baselines_old_runs(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    s3.add(501, "code_reviewer")
    github.add_run(502, hours_ago=10, head_sha="b" * 40)
    github.add_run(503, hours_ago=11, head_sha="c" * 40)
    github.markers["c" * 40] = 200
    code, out = ingest(tmp_path, capsys, cursor=False)
    assert len(verb.calls) == 1 and summary(out)["cursor"] == "missing"
    assert "account run=502 attempt=1 outcome=baselined_pre_capture" in out
    assert "account run=503 attempt=1 outcome=baselined_capture_era" in out and code == 1
    assert github.paths.count("/repos/otl-labs/ontheloop/contents/scripts/personas/transcript_stage.py?ref=" + "b" * 40) == 1


def test_cursor_prunes_runs_shas_and_keys(monkeypatch, tmp_path, capsys) -> None:
    _, s3, _ = install(monkeypatch)
    old, fresh = "2026-11-26T00:00:00Z", "2026-11-28T00:00:00Z"
    keep = {"state": "done", "outcome": "ingested", "last_modified": fresh, "first_seen": fresh, "recorded_at": fresh}
    write_cursor(
        tmp_path / "cursor.json",
        runs={"1": {"attempt": 1, "recorded_at": old}, "2": {"attempt": 1, "recorded_at": fresh}},
        shas={"s1": {"era": "capture", "recorded_at": old}, "s2": {"era": "capture", "recorded_at": fresh}},
        keys={
            "9/1/run/a": keep | {"recorded_at": "2026-11-19T00:00:00Z"},
            "9/1/run/b": keep | {"recorded_at": "2026-11-21T00:00:00Z"},
        },
    )
    s3.keys = [(key(9, "b"), NOW - timedelta(days=7))]
    ingest(tmp_path, capsys)
    cursor = load(tmp_path)
    assert list(cursor["runs"]) == ["2"] and list(cursor["shas"]) == ["s2"]
    assert list(cursor["keys"]) == ["9/1/run/b"]


@pytest.mark.parametrize("form", ["no_verb", "no_project_ref", "unavailable", "status_500", "not_object", "transport"])
def test_writer_without_the_verb_is_unready_and_red(monkeypatch, tmp_path, capsys, form) -> None:
    _, s3, verb = install(monkeypatch)
    s3.add(601, "code_reviewer")
    if form == "no_verb":
        verb.actions = ["describe"]
    elif form == "no_project_ref":
        monkeypatch.setattr(ti, "project_ref_home", lambda root: None)
    elif form == "unavailable":

        def refuse(env, state, budget):
            raise CaptureUnavailable("no_credentials")

        monkeypatch.setattr(ti, "make_client", refuse)
    elif form == "status_500":
        verb.describe = (500, {"actions": [VERB]})
    elif form == "not_object":
        verb.describe = (200, ["list"])
    else:
        verb.invoke = lambda payload: (_ for _ in ()).throw(OSError())
    code, out = ingest(tmp_path, capsys)
    assert code == 1 and summary(out)["writer"] == "unready" and verb.calls == []
    assert summary(out)["s3_listing"] == "complete" and summary(out)["deferred"] == "1"


def test_delivery_budget_ends_before_the_pass_deadline(monkeypatch, tmp_path, capsys) -> None:
    seen = []
    _, _, verb = install(monkeypatch)

    def make(env, state, budget):
        seen.append(budget.remaining())
        return verb

    monkeypatch.setattr(ti, "make_client", make)
    ingest(tmp_path, capsys)
    assert seen and seen[0] <= ti.BUDGET_S - ti.STOP_TAKING_S


def test_output_holds_no_bucket_key_url_or_message(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    _run_with(github, 701, {"code_reviewer": "staged"})
    s3.add(701, "code_reviewer")
    s3.keys.append(("transcript-staging/persona-verdict/v1/not/a/valid/SECRET-KEY.json", NOW))
    verb.answers["code_reviewer"] = (500, {"error_type": "blob_store_access", "message": "SECRET-BODY arn:aws:s3:::bucket"})
    code, out = ingest(tmp_path, capsys)
    assert code == 1 and "unparseable_key" in out and summary(out)["unparseable"] == "1"
    for forbidden in ("SECRET", "arn:", "transcript-staging", "agent-platform-data-lake", "https://", "project_ref"):
        assert forbidden not in out
    s3.fail = BlobStoreUnavailableError("SECRET-MESSAGE")
    code, out = ingest(tmp_path, capsys)
    assert summary(out)["s3_listing"] == "incomplete" and code == 1 and "SECRET" not in out
    s3.fail = BlobStoreAccessError("SECRET-ACCESS")
    _, out = ingest(tmp_path, capsys)
    assert summary(out)["s3_listing"] == "incomplete" and "SECRET" not in out


def test_a_step_fault_never_stops_accounting_or_the_cursor_save(monkeypatch, tmp_path, capsys) -> None:
    github, s3, verb = install(monkeypatch)
    _run_with(github, 901, {"code_reviewer": "skipped no_events"})

    def boom(prefix):
        raise RuntimeError("SECRET")

    s3.list_staged = boom
    code, out = ingest(tmp_path, capsys)
    assert code == 1 and "error=RuntimeError" in out and "SECRET" not in out
    assert "account run=901 attempt=1 outcome=accounted" in out and "901" in load(tmp_path)["runs"]


def test_malformed_cursor_entries_are_dropped_on_load(monkeypatch, tmp_path, capsys) -> None:
    _, s3, verb = install(monkeypatch)
    s3.add(902, "code_reviewer")
    write_cursor(tmp_path / "cursor.json", keys={"902/1/run/code_reviewer": "junk"}, runs={"1": 5}, shas={"x": []})
    code, out = ingest(tmp_path, capsys)
    assert code == 0 and "error=" not in out and len(verb.calls) == 1


def test_an_unwritable_cursor_still_prints_the_summary(monkeypatch, tmp_path, capsys) -> None:
    install(monkeypatch)
    write_cursor(tmp_path / "cursor.json")

    def refuse(path, cursor, now):
        raise OSError("disk")

    monkeypatch.setattr(ti.cur, "save", refuse)
    code, out = ingest(tmp_path, capsys)
    assert code == 1 and "PERSONA_TRANSCRIPT_INGEST keys=" in out
