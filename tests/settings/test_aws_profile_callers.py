"""Every swept caller of the shared AWS profile resolves it when none is given (rec-6328)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import boto3
import pytest

from scripts.aws_profile import AdminProfileRefused, admin_profile_names
from scripts.checks import _budget_recs, _common, _data_quality
from scripts.checks.decisions import standards_census
from scripts.checks.deps import affected_tests
from scripts.ops.drain_glue_orphan import __main__ as drain
from scripts.ops_portal import writer_transport
from scripts.personas import telemetry_send_reconcile
from scripts.roadmap.plan_lint import acceptance
from scripts.telemetry_capture import read_route
from src.common import ducklake_reader_client
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

_CLEARED = ("AWS_PROFILE", "OTL_AWS_PROFILE", "OTL_PROJECT_ROOT", "AWS_ACCESS_KEY_ID", "AWS_LAMBDA_FUNCTION_NAME")


class _Stop(Exception):
    pass


@pytest.fixture
def project(fixture_project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:  # noqa: F811
    for name in _CLEARED:
        monkeypatch.delenv(name, raising=False)
    (fixture_project / "ontheloop" / "project.yaml").write_text(
        "schema_version: 1\nclouds: {aws: {profile: from_setting}}\n", encoding="utf-8"
    )
    return fixture_project


def _recording_session(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen: list[str | None] = []

    def session(profile_name: str | None = None, **_: Any) -> Any:
        seen.append(profile_name)
        raise _Stop

    monkeypatch.setattr(boto3, "Session", session)
    return seen


def _writer(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen = _recording_session(monkeypatch)
    monkeypatch.delenv("OPS_WRITER_SMOKE_SINK", raising=False)
    monkeypatch.delenv("OPS_WRITER_SMOKE_ID", raising=False)
    monkeypatch.setattr(writer_transport, "_resolve_writer_url", lambda profile=None: "https://writer.example")
    monkeypatch.setattr(writer_transport, "_project_ops_record", lambda table, record: record)
    monkeypatch.setattr(ducklake_reader_client, "signing_scope", lambda url, region: ("lambda", region))
    with pytest.raises(_Stop):
        writer_transport._ducklake_write("ops_recommendations", {}, action="write_ops")
    return seen


def _budget(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen: list[str | None] = []
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(_common, "run", lambda *a, **k: MagicMock(stdout="branch"))
    monkeypatch.setattr(_budget_recs, "find_recs", lambda source, profile=None: seen.append(profile) or [])
    monkeypatch.setattr("scripts.ops_data_portal.file_rec", lambda *a, **k: None)
    _budget_recs._file_budget_breach_rec(600.0, ["a.py"], "tests")
    return seen


def _scaffold(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str | None]:
    seen = _recording_session(monkeypatch)
    _data_quality._ensure_fresh_dq_body([], tmp_path / "absent.json")
    return seen


def _manifest_upload(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen = _recording_session(monkeypatch)
    monkeypatch.setenv("S3_LOG_BUCKET", "bucket")
    affected_tests._upload_manifest_best_effort({})
    return seen


@pytest.mark.parametrize("ambient", [None, "someone"])
@pytest.mark.parametrize("seam", ["writer", "budget", "scaffolding", "affected"])
def test_an_omitted_profile_follows_the_resolver(
    seam: str, ambient: str | None, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if ambient:
        monkeypatch.setenv("AWS_PROFILE", ambient)
    runners = {
        "writer": lambda: _writer(monkeypatch),
        "budget": lambda: _budget(monkeypatch),
        "scaffolding": lambda: _scaffold(monkeypatch, tmp_path),
        "affected": lambda: _manifest_upload(monkeypatch),
    }
    assert runners[seam]() == [ambient or "from_setting"]


def test_the_reader_factory_callers_pass_no_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    record = lambda *a, **k: made.append((a, k))  # noqa: E731

    monkeypatch.setattr(ducklake_reader_client, "make_reader", record)
    monkeypatch.setattr(ducklake_reader_client, "fetch_recs_by_ids", lambda reader, ids: ([], []))
    acceptance._default_fetch(["rec-1"])

    monkeypatch.setattr(standards_census, "load", lambda path: {})
    monkeypatch.setattr(standards_census, "verify", lambda census, root: ([], []))
    monkeypatch.setattr(standards_census, "read_owner_defects", lambda *a: [])
    assert standards_census.main(["--verify", "census.yaml", "--read-owners"]) == 0

    monkeypatch.setattr(read_route, "make_routed_reader", record)
    monkeypatch.setattr(telemetry_send_reconcile, "reconcile", lambda *a: 0)
    monkeypatch.setenv("GH_TOKEN", "t")
    argv = ["--repo", "o/r", "--from", "2026-01-01T00:00:00Z", "--to", "2026-01-02T00:00:00Z"]
    assert telemetry_send_reconcile.main(argv) == 0

    assert made == [((), {}), ((), {}), ((), {})]


def _drain(monkeypatch: pytest.MonkeyPatch, *extra: str, phase: tuple[str, ...] = ("close",)) -> tuple[int, list[str | None]]:
    seen: list[str | None] = []

    def dispatch(args: argparse.Namespace) -> Any:
        seen.append(args.profile)
        raise _Stop

    monkeypatch.setattr(drain, "_dispatch", dispatch)
    try:
        return drain.main(["--phase", *phase, "--out", "unused.json", *extra]), seen
    except _Stop:
        return 0, seen


def test_drain_glue_orphan_resolves_an_omitted_profile_and_refuses_an_admin_one(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _drain(monkeypatch) == (0, ["from_setting"])
    assert _drain(monkeypatch, "--profile", "explicit") == (0, ["explicit"])
    monkeypatch.setenv("AWS_PROFILE", "someone")
    assert _drain(monkeypatch) == (0, ["someone"])
    monkeypatch.setenv("AWS_PROFILE", admin_profile_names()[0])
    assert _drain(monkeypatch) == (1, [])
    assert "admin profile" in capsys.readouterr().err
    assert _drain(monkeypatch, phase=("converge", "--step", "verify")) == (1, [])
    for offline in (("remove", "--step", "correlate"), ("remove", "--step", "verify"), ("converge", "--step", "correlate")):
        assert _drain(monkeypatch, phase=offline) == (0, [None])


def test_drain_glue_orphan_keeps_a_named_profile_under_environment_credentials(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "placeholder")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(project / "absent"))
    assert _drain(monkeypatch, "--profile", "named") == (0, ["named"])
    assert _drain(monkeypatch, "--profile", admin_profile_names()[0]) == (1, [])


def _discovery_sessions(monkeypatch: pytest.MonkeyPatch, lookup: Any) -> list[str | None]:
    seen: list[str | None] = []

    def session(profile_name: str | None = None, **_: Any) -> Any:
        seen.append(profile_name)
        return MagicMock(client=MagicMock(side_effect=_Stop))

    monkeypatch.setattr(boto3, "Session", session)
    monkeypatch.setenv("OTL_OPS_VERBS_TRANSPORT", "function_url")
    monkeypatch.delenv("DUCKLAKE_READER_URL", raising=False)
    monkeypatch.delenv("DUCKLAKE_WRITER_URL", raising=False)
    monkeypatch.setattr("subprocess.run", MagicMock(return_value=MagicMock(returncode=1, stdout="")))
    with pytest.raises(RuntimeError, match="cannot reach"):
        lookup()
    return seen


_DISCOVERY_CASES = [(None, None, "from_setting"), (None, "ambient", "ambient"), ("explicit", "ambient", "explicit")]


@pytest.mark.parametrize(("named", "ambient", "expected"), _DISCOVERY_CASES)
def test_reader_discovery_uses_the_setting_when_no_profile_is_given(
    named: str | None, ambient: str | None, expected: str, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if ambient:
        monkeypatch.setenv("AWS_PROFILE", ambient)
    reader = ducklake_reader_client.DuckLakeReader(profile=named)
    assert _discovery_sessions(monkeypatch, reader._reader_url) == [expected, expected]


@pytest.mark.parametrize(("named", "ambient", "expected"), _DISCOVERY_CASES)
def test_writer_discovery_uses_the_setting_when_no_profile_is_given(
    named: str | None, ambient: str | None, expected: str, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if ambient:
        monkeypatch.setenv("AWS_PROFILE", ambient)
    assert _discovery_sessions(monkeypatch, lambda: writer_transport._resolve_writer_url(named)) == [expected, expected]


@pytest.mark.parametrize("seam", ["reader", "writer"])
def test_discovery_refuses_an_admin_name_from_the_setting(seam: str, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "ontheloop" / "project.yaml").write_text(
        f"schema_version: 1\nclouds: {{aws: {{profile: {admin_profile_names()[0]}}}}}\n", encoding="utf-8"
    )
    lookups = {
        "reader": ducklake_reader_client.DuckLakeReader()._reader_url,
        "writer": writer_transport._resolve_writer_url,
    }
    with pytest.raises(AdminProfileRefused):
        _discovery_sessions(monkeypatch, lookups[seam])
