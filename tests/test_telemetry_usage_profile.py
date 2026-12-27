"""The telemetry usage CLI's default reader signs under the clouds.aws.profile setting (rec-6328)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from scripts import telemetry_usage as cli
from scripts.telemetry_capture import read_route
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401


def test_the_default_reader_uses_the_setting(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("AWS_PROFILE", "OTL_AWS_PROFILE", "OTL_PROJECT_ROOT", "AWS_ACCESS_KEY_ID", "AWS_LAMBDA_FUNCTION_NAME"):
        monkeypatch.delenv(name, raising=False)
    (fixture_project / "ontheloop" / "project.yaml").write_text(
        "schema_version: 1\nclouds: {aws: {profile: from_setting}}\n", encoding="utf-8"
    )
    seen: list[str | None] = []

    class Recorder:
        def __init__(self, profile: str | None = None) -> None:
            seen.append(profile)

        def __getattr__(self, name: str) -> Any:
            return lambda *a, **k: []

    monkeypatch.setattr(read_route, "TelemetryReader", Recorder)
    out, err = io.StringIO(), io.StringIO()
    cli.run(["tools", "--from", "2026-10-01", "--to", "2026-10-01"], out=out, err=err)
    assert seen == ["from_setting"]
