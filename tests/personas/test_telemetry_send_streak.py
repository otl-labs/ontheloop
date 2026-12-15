"""scripts.personas.telemetry_send: the transient streak, per-run end lines and upload_failed (rec-6033)."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest

from scripts.personas import telemetry_send as ts
from tests.personas.telemetry_send_fakes import (
    BASELINE,
    NOW,
    FakeGitHub,
    FakeWriter,
    count,
    install_api,
    install_writer,
    make_zip,
    sweep,
    telemetry_zip,
)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    return install_api(monkeypatch)


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> FakeWriter:
    return install_writer(monkeypatch)


def _uploaded(conclusion: str) -> list[dict[str, Any]]:
    return [{"name": "run", "steps": [{"name": ts.UPLOAD_NAME, "conclusion": conclusion}]}]


def _cursor(tmp_path, runs: dict[str, Any] | None = None, unreadable: dict[str, Any] | None = None, baseline: str = BASELINE):
    doc: dict[str, Any] = {"baseline_at": baseline, "runs": runs or {}}
    if unreadable is not None:
        doc["unreadable"] = unreadable
    (tmp_path / "cursor.json").write_text(json.dumps(doc), encoding="utf-8")


def _streak(attempt: int = 1, hours: float = 1) -> dict[str, Any]:
    return {"attempt": attempt, "class": "http_5xx", "recorded_at": ts._stamp(NOW - timedelta(hours=hours))}


def _ends(out: str) -> list[str]:
    return [x for x in out.splitlines() if x.startswith("end run=")]


def test_non_transient_unreadable_still_reds_on_first_sight(api, writer, tmp_path, capsys):
    api.add_run(801)
    api.fail_first.append(["/runs/801/jobs?", False, 403, 1])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "transient") == 0
    assert "unreadable run=801 attempt=1 stage=jobs class=http_4xx tries=1" in out.splitlines()
    assert json.loads((tmp_path / "cursor.json").read_text())["unreadable"] == {}
    api.fail["/repos/otl-labs/ontheloop"] = 502
    api.fail_first.clear()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "transient") == 0
    assert "unreadable run=none attempt=none stage=repo class=http_5xx tries=2" in out.splitlines()
    assert "none" not in json.loads((tmp_path / "cursor.json").read_text())["unreadable"]


def test_unlisted_streak_reds_once_the_listing_is_complete(api, writer, tmp_path, capsys):
    _cursor(tmp_path, unreadable={"700": _streak()})
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unreadable") == 1
    assert "unreadable run=700 attempt=1 stage=unlisted class=streak tries=0" in out.splitlines()
    assert "end run=700 attempt=1 outcome=unreadable" in out.splitlines()
    assert json.loads((tmp_path / "cursor.json").read_text())["unreadable"] == {}
    _cursor(tmp_path, unreadable={"700": _streak()})
    api.fail["/workflows/"] = 500
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "listing=incomplete" in out and "stage=unlisted" not in out
    assert set(json.loads((tmp_path / "cursor.json").read_text())["unreadable"]) == {"700"}


def test_upload_failed_is_not_no_upload(api, writer, tmp_path, capsys):
    api.add_run(901)
    api.jobs[901] = _uploaded("failure")
    api.add_run(902)
    api.jobs[902] = _uploaded("cancelled")
    api.add_run(903)
    api.jobs[903] = _uploaded("skipped")
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "upload_failed") == 2 and count(out, "no_upload") == 1
    assert "upload_failed run=901 attempt=1" in out.splitlines()
    assert "end run=901 attempt=1 outcome=upload_failed" in out.splitlines()
    assert "end run=903 attempt=1 outcome=no_upload" in out.splitlines()


def test_transient_streak_survives_old_cursors_and_is_pruned(api, writer, tmp_path, capsys):
    stale = {"attempt": 1, "recorded_at": ts._stamp(NOW - ts.PRUNE_AGE - timedelta(hours=1))}
    _cursor(tmp_path, unreadable={"700": stale})
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and json.loads((tmp_path / "cursor.json").read_text())["unreadable"] == {}
    (tmp_path / "cursor.json").write_text(json.dumps({"baseline_at": BASELINE, "runs": {}}), encoding="utf-8")
    api.add_run(801)
    api.fail_first.append(["/runs/801/jobs?", False, 500, 2])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "transient") == 1 and "cursor=present" in out


def test_streak_run_is_read_first_and_never_deferred(api, writer, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ts, "GET_CAP", 2)
    for rid, hours in ((902, 1), (903, 2), (901, 5)):
        api.add_run(rid, hours_ago=hours)
        api.jobs[rid] = _uploaded("skipped")
    _cursor(tmp_path, unreadable={"901": _streak()})
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "no_upload") == 1 and count(out, "deferred") == 2
    assert "901" in json.loads((tmp_path / "cursor.json").read_text())["runs"]
    assert "/runs/901/" in next(p for p in api.paths if "/runs/9" in p)
    _cursor(tmp_path, unreadable={"901": _streak(), "902": _streak()})
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unreadable") == 1 and count(out, "deferred") == 1
    assert any("stage=deferred class=streak tries=0" in x for x in out.splitlines())


def test_every_acted_run_prints_one_end_line(api, writer, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ts, "GET_CAP", 8)
    monkeypatch.setenv("DUCKLAKE_TELEMETRY_WRITER_URL", "https://abc.lambda-url.eu-west-2.on.aws/")
    api.add_run(1001, hours_ago=1)
    api.add_artifact(1001, telemetry_zip(1001))
    api.add_run(1002, hours_ago=2)
    api.jobs[1002] = _uploaded("skipped")
    api.add_run(1003, hours_ago=3, repository={"id": 99})
    api.add_run(1006, hours_ago=4)
    api.fail_first.append(["/runs/1006/artifacts?", False, 500, 2])
    api.add_run(1007, hours_ago=5)
    api.add_artifact(1007, make_zip({}))
    api.add_run(1005, hours_ago=6)
    api.add_run(1004, hours_ago=30)
    api.add_run(1008, hours_ago=7)
    _cursor(
        tmp_path, runs={"1008": {"attempt": 1, "recorded_at": ts._stamp(NOW)}}, baseline=ts._stamp(NOW - timedelta(hours=12))
    )
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1
    assert sorted(_ends(out)) == [
        f"end run={rid} attempt=1 outcome={token}"
        for rid, token in (
            (1001, "sent"),
            (1002, "no_upload"),
            (1003, "foreign"),
            (1004, "baselined"),
            (1005, "deferred"),
            (1006, "transient"),
            (1007, "invalid"),
        )
    ]
    api.add_run(1010, hours_ago=0.5)
    api.add_artifact(1010, make_zip({"telemetry-nonexistent_route.json": b"{}"}))
    code, out, _ = sweep(tmp_path, capsys)
    assert "end run=1010 attempt=1 outcome=invalid" in out.splitlines()


def test_dry_run_counts_would_send_and_ends_with_it(api, writer, tmp_path, capsys):
    api.add_run(1101)
    api.add_artifact(1101, telemetry_zip(1101))
    code, out, _ = sweep(tmp_path, capsys, dry=True)
    assert code == 0 and "would_send=1" in out and count(out, "sent") == 0
    assert "end run=1101 attempt=1 outcome=would_send" in out.splitlines()
    code, out, _ = sweep(tmp_path, capsys)
    assert "would_send" not in out
