"""scripts.personas.run_listing: both persona sweeps list every run of their window past GitHub's 1,000-result cap."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from scripts.personas.run_listing import SLICE_HOURS, created_slices
from scripts.personas.telemetry_send_cursor import _parse, _stamp
from tests.personas import transcript_ingest_fakes as ingest_fakes
from tests.personas.telemetry_send_fakes import (
    BASELINE,
    NOW,
    FakeGitHub,
    count,
    install_api,
    install_writer,
    sweep,
    telemetry_zip,
)


def _handled_runs(github: FakeGitHub, total: int, newest: float, span: float) -> dict[str, Any]:
    """total runs spread evenly from newest hours ago over span hours, all already in the returned cursor map."""
    done = {}
    for n in range(total):
        github.add_run(10000 + n, hours_ago=newest + n * span / total)
        done[str(10000 + n)] = {"attempt": 1, "recorded_at": _stamp(NOW)}
    return done


def _send_cursor(tmp_path: Path, runs: dict[str, Any]) -> None:
    (tmp_path / "cursor.json").write_text(json.dumps({"baseline_at": BASELINE, "runs": runs}), encoding="utf-8")


def test_send_listing_over_one_thousand_runs_is_complete(monkeypatch, tmp_path, capsys) -> None:
    github = install_api(monkeypatch)
    install_writer(monkeypatch)
    done = _handled_runs(github, 1500, newest=0.5, span=71)
    oldest = 10000 + 1499
    del done[str(oldest)]
    github.runs[-1]["created_at"] = _stamp(NOW - timedelta(hours=71, minutes=30))
    github.add_artifact(oldest, telemetry_zip(oldest))
    _send_cursor(tmp_path, done)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "PERSONA_TELEMETRY_SEND runs=1500 " in out and "listing=complete" in out
    assert count(out, "handled") == 1499 and f"end run={oldest} attempt=1 outcome=sent" in out.splitlines()


def test_ingest_listing_over_one_thousand_runs_is_complete(monkeypatch, tmp_path, capsys) -> None:
    github, _, _ = ingest_fakes.install(monkeypatch)
    ingest_fakes.write_cursor(tmp_path / "cursor.json", runs=_handled_runs(github, 1200, newest=0.5, span=41))
    _, out = ingest_fakes.ingest(tmp_path, capsys)
    assert ingest_fakes.summary(out)["listing"] == "complete"


def test_a_slice_past_the_github_cap_reds_incomplete(monkeypatch, tmp_path, capsys) -> None:
    github = install_api(monkeypatch)
    install_writer(monkeypatch)
    _send_cursor(tmp_path, _handled_runs(github, 1001, newest=1, span=1))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "listing=incomplete" in out


@pytest.mark.parametrize("hours", [72, 42, 12, 5])
def test_slices_are_disjoint_and_cover_the_window(hours: int) -> None:
    now = datetime(2026, 11, 28, 12, 0, 7, tzinfo=UTC)
    slices = created_slices(now, hours)
    assert slices[0].startswith(">=")
    upper = None
    for item in slices:
        low, _, high = item.removeprefix(">=").partition("..")
        start = _parse(low)
        assert start is not None
        if upper is not None:
            assert _parse(high) == upper - timedelta(seconds=1)
            assert upper - start <= timedelta(hours=SLICE_HOURS)
        upper = start
    assert upper is not None and _stamp(upper) == _stamp(now - timedelta(hours=hours))


def test_shorter_slices_are_disjoint_and_cover_the_window() -> None:
    now = datetime(2026, 11, 28, 12, 0, 7, tzinfo=UTC)
    assert created_slices(now, 1, timedelta(minutes=25)) == [
        ">=2026-11-28T11:35:07Z",
        "2026-11-28T11:10:07Z..2026-11-28T11:35:06Z",
        "2026-11-28T11:00:07Z..2026-11-28T11:10:06Z",
    ]
