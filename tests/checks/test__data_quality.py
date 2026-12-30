"""scripts/checks/_data_quality.py: when the full tier's data-quality step runs, skips and fails."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts import aws_identity
from scripts.checks import _common, _data_quality, validation_result


@pytest.mark.parametrize(
    ("age_s", "error", "started", "status", "labels"),
    [
        (None, None, True, "enforced", []),
        (7200, None, True, "enforced", []),
        (60, None, False, "skipped", []),
        (None, RuntimeError("Token has expired"), False, "skipped", []),
        (
            None,
            RuntimeError("boom"),
            False,
            "failed",
            ["Ensure fresh DQ results: unexpected credential-check error (RuntimeError: boom)"],
        ),
    ],
)
def test_the_step_runs_skips_or_fails(
    age_s: int | None,
    error: Exception | None,
    started: bool,
    status: str,
    labels: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results = tmp_path / "logs" / "debug" / "dq-latest.json"
    results.parent.mkdir(parents=True)
    if age_s is not None:
        results.write_text("{}", encoding="utf-8")
        os.utime(results, (time.time() - age_s,) * 2)
    run = MagicMock(return_value=MagicMock(returncode=0))
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(_common, "run", run)
    monkeypatch.setattr(aws_identity, "probe_credentials", MagicMock(side_effect=error))
    monkeypatch.setattr(validation_result, "_OUTCOMES", [])
    failed: list[str] = []
    _data_quality.ensure_fresh_dq_results(failed)
    assert failed == labels
    assert [call.args[0] for call in run.call_args_list] == (
        [[_common.PYTHON, "-m", "scripts.data_quality_runner"]] if started else []
    )
    assert validation_result._OUTCOMES[-1].status == status
