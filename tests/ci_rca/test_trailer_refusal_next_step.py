"""rec-4088: a Decision 186 refusal leaves an annotation, the fix sha and the sanctioned next step."""

from __future__ import annotations

import hashlib
from unittest.mock import patch

import pytest

from scripts.ops_portal.ci_rca_lifecycle import close_recs_from_trailer

_FIX = "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
_ACCEPTANCE = "pytest tests/x.py::test_y"


@pytest.fixture(autouse=True)
def _code_bearing_changed_set():
    with (
        patch("scripts.ops_portal.ci_rca_lifecycle.changed_files", return_value={"scripts/x.py"}),
        patch("scripts.ops_portal.ci_rca_lifecycle.proof_file.closing_refusal", return_value=[]),
    ):
        yield


def _verdict(**over) -> dict:
    record = {
        "rec_id": "rec-1",
        "sha": _FIX,
        "acceptance_sha256": hashlib.sha256(_ACCEPTANCE.encode()).hexdigest(),
        "verdict": "holds",
    }
    return record | over


def _run(verdict, existing=None, stamp=None) -> int:
    from scripts.ops_data_portal import ClosureArtifactRequired

    row = existing or {"status": "open", "source": "ci_rca", "acceptance": _ACCEPTANCE}
    with (
        patch("scripts.ops_data_portal.update_rec", side_effect=ClosureArtifactRequired("no artifact")),
        patch("scripts.ops_portal.ci_rca_lifecycle.stamp_fixed_by_sha", stamp or (lambda *a, **k: None)),
    ):
        return close_recs_from_trailer(
            ["rec-1"],
            _FIX,
            "https://x/actions/runs/1",
            {"rec-1": row},
            acceptance_verdicts={"rec-1": verdict} if verdict else {},
            require_acceptance_verdict=False,
        )


def test_refusal_with_holds_verdict_prints_annotation_and_next_command(capsys) -> None:
    assert _run(_verdict()) == 0
    out = capsys.readouterr().out
    assert f"::warning title=Decision 186 closure refusal::rec-1 left OPEN after its fix {_FIX} merged" in out
    assert "rec-autoclose: next step for rec-1:" in out
    assert f"--closure-fix-sha {_FIX}" in out and "--status closed" in out
    assert "--closure-verdict satisfied --verdict-run 1" in out


def test_refusal_without_holds_verdict_prints_no_close_command(capsys) -> None:
    assert _run(_verdict(verdict="fails")) == 0
    out = capsys.readouterr().out
    assert "no hand close for rec-1: acceptance verdict is fails" in out
    assert "next step for" not in out
    assert _run(None) == 0
    assert "acceptance verdict is absent" in capsys.readouterr().out


def test_refusal_stamps_fixed_by_sha_and_exits_zero() -> None:
    calls = []
    assert _run(_verdict(), stamp=lambda rec, sha, profile=None: calls.append((rec, sha))) == 0
    assert calls == [("rec-1", _FIX)]


def test_stamp_failure_on_refusal_keeps_exit_zero(capsys) -> None:
    def boom(*a, **k):
        raise RuntimeError("no writer")

    assert _run(_verdict(), stamp=boom) == 0
    assert "WARN could not stamp fixed_by_sha on rec-1: no writer" in capsys.readouterr().out


def test_summary_mirror_writes_when_env_set(tmp_path, monkeypatch) -> None:
    from scripts.ops_portal import closure_refusal

    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    closure_refusal.mirror_refusal_to_step_summary("H", "M")
    assert "## H" in path.read_text(encoding="utf-8")


def test_recover_refusal_prints_approval_ref_basis(capsys) -> None:
    from scripts.ops_data_portal import ClosureArtifactRequired

    row = {"status": "open", "source": "ci_rca", "acceptance": _ACCEPTANCE}
    with (
        patch("scripts.ops_data_portal.update_rec", side_effect=ClosureArtifactRequired("no artifact")),
        patch("scripts.ops_portal.ci_rca_lifecycle.stamp_fixed_by_sha", lambda *a, **k: None),
    ):
        close_recs_from_trailer(
            ["rec-1"],
            _FIX,
            "recover: merge_step recover",
            {"rec-1": row},
            acceptance_verdicts={"rec-1": _verdict()},
            require_acceptance_verdict=False,
        )
    out = capsys.readouterr().out
    assert "--closure-verdict satisfied --closure-approval-ref <operator approval ref>" in out
    assert "--verdict-run" not in out


_RUN = "https://github.com/o/r/actions/runs/123"
_APPROVAL = "--closure-verdict satisfied --closure-approval-ref <operator approval ref>"


@pytest.mark.parametrize(
    "run_url",
    [
        _RUN,
        f"{_RUN}/",
        f"{_RUN}/job/456",
        f"{_RUN}/attempts/2",
        f"{_RUN}/attempts/2/",
        f"{_RUN}/attempts/2#summary-456",
        f"{_RUN}?pr=7",
        f"{_RUN}/job/456?pr=7#step:3:9",
    ],
)
def test_basis_flags_ignores_job_and_attempt_suffix(run_url: str) -> None:
    from scripts.ops_portal.closure_refusal import _basis_flags

    assert _basis_flags(run_url) == "--closure-verdict satisfied --verdict-run 123"


@pytest.mark.parametrize(
    "run_url",
    [
        "",
        "https://github.com/o/r/runs/456",
        "https://github.com/o/r/actions/runs/unknown",
        "https://github.com/o/r/actions/runs/12x",
        "https://github.com/o/r/pull/12",
        "https://github.com/o/r/pull/12?next=/actions/runs/123",
        "merge_step recover (operator session, no workflow run)",
        "ftp://github.com/o/r/actions/runs/123",
    ],
)
def test_basis_flags_prints_the_approval_ref_when_the_url_names_no_run(run_url: str) -> None:
    from scripts.ops_portal.closure_refusal import _basis_flags

    assert _basis_flags(run_url) == _APPROVAL
