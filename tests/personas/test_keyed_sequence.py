"""The keyed-sequence verb: scout first, per-route pipes the sequencer never reads, own ordinals, record-only exit."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import keyed_sequence as ks

SCOUT, CRITIC = "decision_scout", "plan_critic"


class FakePopen:
    spawned: list[FakePopen] = []
    codes: dict[str, int] = {}

    def __init__(self, argv: list[str], env: dict[str, str], **pipes: int) -> None:
        self.argv, self.env, self.pipes = argv, env, pipes
        self.open_at_spawn = {fd: _is_open(fd) for fd in pipes.values()}
        FakePopen.spawned.append(self)

    def wait(self) -> int:
        return FakePopen.codes.get(self.argv[-1] if self.argv[-1] != "run" else "launcher", 0)


def _is_open(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return False
    return True


@pytest.fixture(autouse=True)
def _fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    FakePopen.spawned, FakePopen.codes = [], {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ks.subprocess, "Popen", FakePopen)
    for var in (ks.SELECTOR, ks.ORDINAL_VAR, ks.OUTAGE_VAR, "GITHUB_JOB", "GITHUB_OUTPUT"):
        monkeypatch.delenv(var, raising=False)


def _routes(routes: Any) -> None:
    Path("prepared").mkdir(exist_ok=True)
    Path("prepared/routes.json").write_text(json.dumps({"routes": routes}), encoding="utf-8")


def _kinds() -> list[tuple[str, str]]:
    return [(p.argv[-1] if p.argv[0] == sys.executable else "launcher", p.env[ks.SELECTOR]) for p in FakePopen.spawned]


def test_routes_run_scout_first_each_through_its_own_pipes() -> None:
    _routes([CRITIC, SCOUT])
    assert ks.main([]) == 0
    assert _kinds() == [
        ("persona-request", SCOUT),
        ("launcher", SCOUT),
        ("persona-record", SCOUT),
        ("persona-request", CRITIC),
        ("launcher", CRITIC),
        ("persona-record", CRITIC),
    ]
    for start in (0, 3):
        request, launcher, record = FakePopen.spawned[start : start + 3]
        assert set(request.pipes) == {"stdout"} and set(record.pipes) == {"stdin"}
        ends = [request.pipes["stdout"], launcher.pipes["stdin"], launcher.pipes["stdout"], record.pipes["stdin"]]
        assert len(set(ends)) == 4 and all(request.open_at_spawn.values())
    assert not any(_is_open(fd) for p in FakePopen.spawned for fd in p.pipes.values())


def test_the_key_never_reaches_the_sequencer(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the sequencer read a pipe")

    monkeypatch.setattr(os, "read", refuse)
    _routes([SCOUT])
    assert ks.main([]) == 0
    text = Path(ks.__file__).read_text(encoding="utf-8")
    for needle in ("os.read", "communicate", "PIPE", "fdopen", "os.fdopen"):
        assert needle not in text


def test_launcher_argv_is_the_fixed_sudo_line() -> None:
    assert ks.LAUNCHER_ARGV == [
        "sudo",
        "/usr/bin/python3",
        "-I",
        "-S",
        "/usr/local/lib/persona-egress/egress_launcher.py",
        "run",
    ]
    text = Path(ks.__file__).read_text(encoding="utf-8")
    assert [ln for ln in text.splitlines() if "egress_launcher" in ln and "sudo" in ln] == [
        ln for ln in text.splitlines() if ln.startswith("LAUNCHER_ARGV =")
    ]


def test_non_pair_route_lists_refuse(capsys: pytest.CaptureFixture[str]) -> None:
    for routes in ([], [SCOUT, SCOUT], [SCOUT, "canary_persona"], [CRITIC, SCOUT, "x"], ["Bad-Id"], "scout", None):
        _routes(routes)
        assert ks.main([]) == 1
        assert "PERSONA-SEQUENCE REFUSED" in capsys.readouterr().err
    assert FakePopen.spawned == []


def test_each_route_gets_its_own_run_ordinal_and_run_ref() -> None:
    _routes([SCOUT, CRITIC])
    ks.main([])
    ordinals = {p.env[ks.SELECTOR]: p.env[ks.ORDINAL_VAR] for p in FakePopen.spawned}
    assert ordinals == {SCOUT: "1", CRITIC: "2"}
    assert ks.retry_ordinal({ks.SELECTOR: SCOUT, ks.ORDINAL_VAR: "2"}) == 2
    assert ks.retry_ordinal({}) == 1
    assert ks.retry_ordinal({ks.ORDINAL_VAR: "2"}) is None


def test_fallback_runs_only_outage_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_JOB", "run-fallback")
    monkeypatch.setenv(ks.OUTAGE_VAR, CRITIC)
    _routes([SCOUT, CRITIC])
    assert ks.main([]) == 0
    assert {r for _k, r in _kinds()} == {CRITIC}


def test_outage_routes_refuse_unknown_duplicate_or_malformed_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_JOB", "run-fallback")
    _routes([SCOUT, CRITIC])
    for raw in (f"{CRITIC} {CRITIC}", "other_route", "Bad-Id", f"{CRITIC}  {SCOUT}", f" {CRITIC}"):
        monkeypatch.setenv(ks.OUTAGE_VAR, raw)
        assert ks.main([]) == 1
    assert FakePopen.spawned == []


def test_empty_outage_routes_run_every_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_JOB", "run-fallback")
    monkeypatch.setenv(ks.OUTAGE_VAR, "")
    _routes([SCOUT, CRITIC])
    assert ks.main([]) == 0
    assert [r for k, r in _kinds() if k == "persona-record"] == [SCOUT, CRITIC]


def test_outputs_written_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_JOB", "run")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    Path("results").mkdir()
    Path("results/outage-plan_critic.json").write_text("{}", encoding="utf-8")
    _routes([SCOUT, CRITIC])
    assert ks.main([]) == 0
    assert out.read_text(encoding="utf-8") == "primary_outage=true\noutage_routes=plan_critic\n"


def test_exit_follows_record_status_only() -> None:
    _routes([SCOUT, CRITIC])
    FakePopen.codes = {"persona-request": 1, "launcher": 1, "persona-record": 0}
    assert ks.main([]) == 0
    FakePopen.spawned = []
    FakePopen.codes = {"persona-record": 1}
    assert ks.main([]) == 1
    assert len(FakePopen.spawned) == 6


def test_sequence_line_per_route(capsys: pytest.CaptureFixture[str]) -> None:
    _routes([SCOUT, CRITIC])
    FakePopen.codes = {"persona-record": 3}
    ks.main([])
    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("PERSONA-SEQUENCE ")]
    assert lines == [
        f"PERSONA-SEQUENCE route={SCOUT} ordinal=1 request=0 launcher=0 record=3",
        f"PERSONA-SEQUENCE route={CRITIC} ordinal=2 request=0 launcher=0 record=3",
    ]


def test_child_argv_are_the_pinned_constants() -> None:
    run_py = str(Path(ks.__file__).resolve().parent / "run.py")
    assert ks.REQUEST_ARGV == [sys.executable, "-I", run_py, "persona-request"]
    assert ks.RECORD_ARGV == [sys.executable, "-I", run_py, "persona-record"]


def test_absent_routes_json_refuses(capsys: pytest.CaptureFixture[str]) -> None:
    assert ks.main([]) == 1
    assert "routes.json is absent" in capsys.readouterr().err
    Path("prepared").mkdir()
    Path("prepared/routes.json").write_text("{not json", encoding="utf-8")
    assert ks.main([]) == 1
