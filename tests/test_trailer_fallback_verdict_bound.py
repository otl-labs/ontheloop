"""rec-4770: a writer or reader error in the trailer-closure job prints the verdict and a verdict-bound next step."""

from __future__ import annotations

import hashlib
import json
import shlex
from unittest.mock import patch

import pytest

from tests.fixtures.ops_rec_rows import reader_rec_row

_FIX = "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
_RUN = "https://github.com/x/y/actions/runs/1"
_ACCEPTANCE_SHA = hashlib.sha256(reader_rec_row()["acceptance"].encode("utf-8")).hexdigest()


@pytest.fixture(autouse=True)
def _env_and_merge_leg(monkeypatch):
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    with (
        patch("scripts.ops_portal.ci_rca_lifecycle.changed_files", return_value={"scripts/example.py"}),
        patch("scripts.ops_portal.ci_rca_lifecycle.proof_file.closing_refusal", return_value=[]),
    ):
        yield


def _verdict(kind: str = "holds") -> dict:
    return {"rec_id": "rec-1", "sha": _FIX, "acceptance_sha256": _ACCEPTANCE_SHA, "verdict": kind}


def _run(capsys, verdict: dict | None, row: dict | None = None, run_url: str = _RUN):
    from scripts.ops_portal.ci_rca_lifecycle import close_recs_from_trailer

    row = row if row is not None else reader_rec_row(id="rec-1")
    with patch("scripts.ops_data_portal.update_rec", side_effect=RuntimeError("reader unreachable")):
        rc = close_recs_from_trailer(
            ["rec-1"],
            _FIX,
            run_url,
            {"rec-1": row},
            acceptance_verdicts={"rec-1": verdict} if verdict else {},
        )
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


class TestFallbackVerdictBound:
    def test_transport_error_with_holds_verdict_prints_verdict_and_hand_close(self, capsys) -> None:
        rc, out, err = _run(capsys, _verdict())
        assert rc == 1
        assert "(acceptance verdict: holds)" in err
        assert "rec-autoclose: next step for rec-1: " in out and "--status closed" in out
        assert "no hand close" not in out

    def test_transport_error_with_fails_verdict_prints_rerun_not_close(self, capsys) -> None:
        _rc, out, err = _run(capsys, _verdict("fails"))
        assert "(acceptance verdict: fails)" in err
        assert "next step for" not in out and "--status closed" not in out
        assert f"re-run {_RUN} so the gate decides again" in out

    def test_transport_error_without_verdict_prints_absent_and_rerun(self, capsys) -> None:
        _rc, out, err = _run(capsys, None)
        assert "(acceptance verdict: absent)" in err
        assert "no hand close for rec-1" in out and "--status closed" not in out

    def test_transport_error_keeps_exit_one_and_error_prefix(self, capsys) -> None:
        rc, _out, err = _run(capsys, _verdict("fails"))
        assert rc == 1
        assert err.startswith("rec-autoclose: ERROR closing rec-1: reader unreachable")

    def test_escape_classified_hand_close_names_artifact_and_fix_sha(self, capsys) -> None:
        row = reader_rec_row(id="rec-1", source="ci_rca", context_v2_json=json.dumps({"escape_class": "no-edge"}))
        _rc, out, _err = _run(capsys, _verdict(), row)
        assert "--closure-artifact <kind:ref the fix added or changed>" in out
        assert f"--closure-fix-sha {_FIX}" in out
        assert "then stamp" not in out

    def test_range_bound_transport_error_prints_no_hand_close(self, capsys, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_SHA", "f" * 40)
        _rc, out, _err = _run(capsys, _verdict())
        assert "--status closed" not in out and "next step for" not in out
        assert "TRAILER-RANGE" in out and f"re-run {_RUN}" in out

    def test_blob_less_hand_close_command_lands_through_cli(self, capsys) -> None:
        from scripts.ops_data_portal import main

        row = reader_rec_row(id="rec-1", source="ci_rca")
        _rc, out, _err = _run(capsys, _verdict(), row)
        line = next(x for x in out.splitlines() if x.startswith("rec-autoclose: next step for rec-1: "))
        cmd = line.split(": ", 2)[2]
        assert "--closure-fix-sha" not in cmd
        assert "then stamp rec-1" in out
        assert "--closure-verdict satisfied --verdict-run 1" in cmd
        argv = shlex.split(cmd)[3:]
        from scripts.ops_portal.trailer_run_verdict import RunVerdict

        run_verdict = RunVerdict(_verdict(), _FIX, _FIX, _RUN, None)
        with (
            patch("scripts.ops_portal.trailer_run_verdict.read_run_verdict", return_value=run_verdict),
            patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=row),
            patch("scripts.ops_data_portal._ducklake_write", return_value={"ok": True}) as mock_write,
            patch("scripts.ops_data_portal._sync_table"),
        ):
            assert main(argv) == 0
        mock_write.assert_called_once()
        assert mock_write.call_args.args[1]["status"] == "closed"

    def test_non_ci_rca_blob_less_hand_close_has_no_stamp_line(self, capsys) -> None:
        _rc, out, _err = _run(capsys, _verdict(), reader_rec_row(id="rec-1", source="planning"))
        assert "rec-autoclose: next step for rec-1: " in out and "--closure-fix-sha" not in out
        assert "then stamp" not in out

    def test_non_https_run_url_says_re_run_the_recover_command(self, capsys) -> None:
        by_hand = "merge_step recover (operator session, no workflow run)"
        _rc, out, _err = _run(capsys, _verdict("fails"), run_url=by_hand)
        assert "current acceptance; re-run the recover command so the gate decides again" in out
