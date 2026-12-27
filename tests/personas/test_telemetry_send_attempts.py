"""scripts.personas.telemetry_send: results artifacts carry the attempt that uploaded them (rec-6362)."""

from __future__ import annotations

import pytest

from scripts.personas import telemetry_send as ts
from tests.personas.telemetry_send_fakes import (
    FakeGitHub,
    FakeWriter,
    count,
    install_api,
    install_writer,
    sweep,
    telemetry_zip,
)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    return install_api(monkeypatch)


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> FakeWriter:
    return install_writer(monkeypatch)


def test_results_artifacts_are_admitted_with_or_without_their_attempt():
    for name, (job, _) in ts.ARTIFACTS.items():
        assert [ts.results_job(n) for n in (name, f"{name}-1", f"{name}-12")] == [job] * 3
        assert [ts.results_job(n) for n in (f"{name}-", f"{name}-0", f"{name}-x", f"x{name}", None)] == [None] * 5


def test_every_attempts_results_artifact_is_sent(api, writer, tmp_path, capsys):
    api.add_run(720, attempt=2)
    api.add_artifact(720, telemetry_zip(720), name="persona-verdict-results-2")
    api.add_artifact(720, telemetry_zip(720), name="persona-verdict-results")
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "sent") == 2 and count(out, "no_upload") == 0
