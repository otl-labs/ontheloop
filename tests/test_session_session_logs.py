"""The session append logs: one home under the runtime root and one local write (rec-6938)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.session import session_logs
from tests.fixtures.project_root import fixture_project  # noqa: F401


def test_each_log_sits_in_the_clones_own_state(fixture_project: Path) -> None:  # noqa: F811
    logs = fixture_project / "ontheloop" / ".local" / "logs"
    assert [session_logs.log_path(name) for name in session_logs.APPEND_LOGS] == [
        logs / ".session-metrics-log.jsonl",
        logs / ".plan-audit-log.jsonl",
    ]


def test_an_append_creates_the_folder_and_adds_one_line(fixture_project: Path) -> None:  # noqa: F811
    path = session_logs.log_path(session_logs.METRICS_LOG_NAME)
    session_logs.append_line(path, {"n": 1})
    session_logs.append_line(path, {"n": 2})
    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [{"n": 1}, {"n": 2}]
    assert not (fixture_project / "logs").exists()


def test_a_failed_append_is_never_silent(fixture_project: Path) -> None:  # noqa: F811
    path = session_logs.log_path(session_logs.METRICS_LOG_NAME)
    path.mkdir(parents=True)
    with pytest.raises(OSError):
        session_logs.append_line(path, {"n": 1})
