"""A new catalog connection prints how long each of its steps took (rec-5042)."""

from __future__ import annotations

import json
import sys
import time
import types
from typing import Any

import pytest

from src.common import ducklake_metrics as metrics
from src.common import ducklake_runtime as rt

_DSN = {"host": "secret-host", "dbname": "d", "username": "secret-user", "password": "secret-pass"}  # pragma: allowlist secret
_STEPS = [
    "import_boto3",
    "dsn_client",
    "dsn_fetch",
    "import_duckdb",
    "start_engine",
    "load_ducklake",
    "load_httpfs",
    "load_postgres",
    "s3_credentials",
    "attach_catalog",
]


class _Engine:
    """A DuckDB connection whose named statements are slow, so a test can tell which step a delay lands on."""

    def __init__(self, slow: dict[str, float] | None = None, fail: str | None = None) -> None:
        self.slow, self.fail = slow or {}, fail

    def execute(self, sql: str, _params: Any = None) -> _Engine:
        if self.fail and sql.startswith(self.fail):
            raise RuntimeError("could not reach secret-host")
        time.sleep(next((s for start, s in self.slow.items() if sql.startswith(start)), 0))
        return self

    def fetchall(self) -> list[Any]:
        return []

    def close(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _fresh_process(monkeypatch: pytest.MonkeyPatch):
    rt.reset_warm_connection()
    monkeypatch.setattr(metrics, "_process_connects", 0)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "fn-under-test")
    client = types.SimpleNamespace(get_parameter=lambda **_: {"Parameter": {"Value": json.dumps(_DSN)}})
    boto3 = types.SimpleNamespace(Session=lambda **_: types.SimpleNamespace(client=lambda _name: client))
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setattr(rt, "assert_duckdb_version", lambda _module: "1.5.4")
    monkeypatch.setattr(rt.ducklake_spike, "_set_s3_credentials", lambda _con, profile=None: None)
    yield
    rt.reset_warm_connection()


def _connect(monkeypatch: pytest.MonkeyPatch, engine: _Engine, **kwargs: Any) -> Any:
    monkeypatch.setattr(rt.ducklake_spike, "_require_duckdb", lambda: types.SimpleNamespace(connect=lambda: engine))

    def opener() -> Any:
        return rt.open_connection(dsn=rt.fetch_dsn("/secret/x"), data_path="s3://b/p/", extension_directory="/opt/e")

    return rt.get_warm_connection(opener=opener, **kwargs)


def _lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"ducklake_connect"' in line]


def test_open_connection_reports_each_cold_step_timer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _connect(monkeypatch, _Engine(slow={"LOAD httpfs": 0.3}))
    (line,) = _lines(capsys)
    assert {k: v for k, v in line.items() if k not in ("steps", "total_ms")} == {
        "event": "ducklake_connect",
        "function": "fn-under-test",
        "slot": "ops",
        "ok": True,
        "process_connects": 0,
    }
    assert [s["step"] for s in line["steps"]] == _STEPS
    assert all(set(s) == {"step", "ms", "cpu_ms", "disk_kb", "major_faults"} for s in line["steps"])
    assert all(type(v) is int for s in line["steps"] for k, v in s.items() if k != "step")
    by_step = {s["step"]: s for s in line["steps"]}
    assert by_step["load_httpfs"]["ms"] >= 300 > by_step["load_httpfs"]["cpu_ms"]
    assert max(by_step, key=lambda name: by_step[name]["ms"]) == "load_httpfs"
    assert line["total_ms"] >= sum(s["ms"] for s in line["steps"]) - len(_STEPS)


def test_a_reused_connection_prints_nothing_and_a_reopen_counts_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _connect(monkeypatch, _Engine())
    _connect(monkeypatch, _Engine())
    _connect(monkeypatch, _Engine(), force_reopen=True)
    _connect(monkeypatch, _Engine(), slot="telemetry")
    assert [(line["process_connects"], line["slot"]) for line in _lines(capsys)] == [(0, "ops"), (1, "ops"), (2, "telemetry")]


def test_a_failed_connect_prints_the_step_it_stopped_at_and_no_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(RuntimeError, match="could not reach"):
        _connect(monkeypatch, _Engine(fail="ATTACH"))
    out = capsys.readouterr().out
    line = json.loads(out)
    assert line["ok"] is False and line["steps"][-1]["step"] == "attach_catalog"
    assert "secret" not in out


def test_a_connect_outside_the_warm_cache_prints_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(rt.ducklake_spike, "_require_duckdb", lambda: types.SimpleNamespace(connect=_Engine))
    rt.open_connection(dsn=_DSN, data_path="s3://b/p/", extension_directory="/opt/e")
    assert capsys.readouterr().out == ""
