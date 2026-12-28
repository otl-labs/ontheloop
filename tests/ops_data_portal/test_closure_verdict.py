"""rec-3096: the CLI close rule (scripts.ops_portal.closure_verdict)."""

from __future__ import annotations

import hashlib
import json
from unittest.mock import patch

import pytest

from scripts.ops_portal import closure_gate, closure_verdict
from scripts.ops_portal.closure_basis import attested_record_for
from scripts.ops_portal.closure_verdict import cli_close_basis, close_verdicts
from scripts.ops_portal.trailer_run_verdict import RunVerdict

_SHA = "a" * 40
_URL = "https://github.com/x/y/actions/runs/7"


def _record(**over) -> dict:
    return {"rec_id": "rec-1", "sha": _SHA, "acceptance_sha256": "0" * 64, "verdict": "holds"} | over


def _reader(record=None, refusal=None):
    def read(rec_id: str, run_id: int) -> RunVerdict:
        return RunVerdict(record, _SHA if record else None, _SHA, _URL, refusal)

    return read


def test_non_close_refuses_basis_flags() -> None:
    assert cli_close_basis("rec-1", "open", "r", None, None, None).resolution == "r"
    with pytest.raises(ValueError, match="only to a close"):
        cli_close_basis("rec-1", "open", None, "satisfied", None, None)


def test_unknown_verdict_refused() -> None:
    with pytest.raises(ValueError, match="--closure-verdict is required"):
        cli_close_basis("rec-1", "closed", None, None, None, "ok")
    with pytest.raises(ValueError, match="is not one of"):
        cli_close_basis("rec-1", "closed", None, "bogus", None, "ok")


def test_satisfied_run_holds_passes_record_and_census_sha() -> None:
    basis = cli_close_basis("rec-1", "closed", "fixed", "satisfied", 7, None, read_verdict=_reader(_record()))
    assert basis.update_kwargs == {"acceptance_verdict": _record(), "closing_sha": _SHA}
    assert basis.resolution == f"fixed [closure_verdict=satisfied; verdict_run={_URL}]"
    assert _record()["sha"] == _SHA


def test_satisfied_run_fails_refused() -> None:
    with pytest.raises(ValueError, match="fails never closes"):
        cli_close_basis("rec-1", "closed", None, "satisfied", 7, None, read_verdict=_reader(_record(verdict="fails")))


def test_satisfied_run_refusal_text_raised() -> None:
    with pytest.raises(ValueError, match="re-run the thing"):
        cli_close_basis("rec-1", "closed", None, "satisfied", 7, None, read_verdict=_reader(None, "re-run the thing"))


def test_unusable_run_id_refused() -> None:
    with pytest.raises(ValueError, match="run 0 unusable"):
        cli_close_basis("rec-1", "closed", None, "satisfied", 0, None, read_verdict=_reader(None, "run 0 unusable"))


def test_reclose_refuses_record_for_another_rec() -> None:
    with pytest.raises(ValueError, match="not rec-1"):
        cli_close_basis("rec-1", "closed", None, "satisfied", 7, None, read_verdict=_reader(_record(rec_id="rec-2")))


def test_semantic_verdict_needs_approval_ref() -> None:
    with pytest.raises(ValueError, match="needs --closure-approval-ref"):
        cli_close_basis("rec-1", "closed", None, "superseded", None, None)
    with pytest.raises(ValueError, match="no whitespace"):
        cli_close_basis("rec-1", "closed", None, "superseded", None, "two words")
    with pytest.raises(ValueError, match="applies only to --closure-verdict satisfied"):
        cli_close_basis("rec-1", "closed", None, "superseded", 7, None, read_verdict=_reader(_record()))
    assert cli_close_basis("rec-1", "closed", "r", "satisfied", None, "ok-1").update_kwargs == {
        "acceptance_verdict": attested_record_for("rec-1", "ok-1", "satisfied")
    }


def test_operator_declined_requires_declined_status() -> None:
    with pytest.raises(ValueError, match="only with --status declined"):
        cli_close_basis("rec-1", "closed", None, "operator_declined", None, "ok")
    assert cli_close_basis("rec-1", "declined", None, "operator_declined", None, "ok").resolution == (
        "[closure_verdict=operator_declined; approval_ref=ok]"
    )


def test_one_basis_only() -> None:
    with pytest.raises(ValueError, match="one basis"):
        cli_close_basis("rec-1", "closed", None, "satisfied", 7, "ok", read_verdict=_reader(_record()))


def test_resolution_carries_verdict_and_basis() -> None:
    assert cli_close_basis("rec-1", "superseded", None, "duplicate", None, "chat-1").resolution == (
        "[closure_verdict=duplicate; approval_ref=chat-1]"
    )


def test_verdicts_read_from_relevance_contract() -> None:
    import yaml

    from scripts.paths import contract

    doc = yaml.safe_load(contract("recommendation-relevance.yaml").read_text(encoding="utf-8"))
    assert close_verdicts() == doc["closure_split"]["close_proposed"]["verdicts"] + ["operator_declined"]
    with (
        patch.object(closure_verdict.yaml, "safe_load", return_value={}),
        pytest.raises(ValueError, match="recommendation-relevance"),
    ):
        close_verdicts()


def test_portal_closure_excludes_reader() -> None:
    from scripts.dependency_graph import build_graph, forward_closure, import_subgraph

    closure = forward_closure(import_subgraph(build_graph()), "scripts.ops_data_portal")
    assert "scripts.ops_portal.trailer_run_verdict" not in closure
    assert "scripts.backlog_health.probe" not in closure


def test_cli_satisfied_close_lands_through_update_rec() -> None:
    pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")
    from scripts.ops_data_portal import main
    from tests.fixtures.ops_rec_rows import reader_rec_row

    row = reader_rec_row(id="rec-1")
    sha = hashlib.sha256(row["acceptance"].encode("utf-8")).hexdigest()
    good = RunVerdict(_record(acceptance_sha256=sha), _SHA, _SHA, _URL, None)
    argv = ["--update-rec", "rec-1", "--status", "closed", "--closure-verdict", "satisfied", "--verdict-run", "7"]
    with (
        patch("scripts.ops_portal.trailer_run_verdict.read_run_verdict", return_value=good),
        patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=row),
        patch("scripts.ops_data_portal._ducklake_write", return_value={"ok": True}) as write,
        patch("scripts.ops_data_portal._sync_table"),
    ):
        assert main(argv) == 0
    assert "verdict_run" in json.dumps(write.call_args, default=str)
    stale = RunVerdict(_record(acceptance_sha256="f" * 64), _SHA, _SHA, _URL, None)
    with (
        patch("scripts.ops_portal.trailer_run_verdict.read_run_verdict", return_value=stale),
        patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=row),
        patch("scripts.ops_data_portal._ducklake_write", return_value={"ok": True}) as write,
        patch("scripts.ops_data_portal._sync_table"),
    ):
        assert main(argv) == 1
    assert not write.called


def test_every_accepted_cli_close_carries_a_record() -> None:
    accepted = 0
    for status in sorted(closure_gate.bound_statuses()):
        for verdict in close_verdicts():
            if verdict == "operator_declined" and status != "declined":
                continue
            by_approval = cli_close_basis("rec-1", status, None, verdict, None, "ok-1")
            assert by_approval.update_kwargs["acceptance_verdict"] == attested_record_for("rec-1", "ok-1", verdict)
            accepted += 1
            if verdict == "satisfied":
                by_run = cli_close_basis("rec-1", status, None, verdict, 7, None, read_verdict=_reader(_record()))
                assert by_run.update_kwargs["acceptance_verdict"] == _record()
    assert accepted


def test_cli_approval_close_lands_through_update_rec() -> None:
    pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")
    from scripts.ops_data_portal import main
    from tests.fixtures.ops_rec_rows import reader_rec_row

    argv = ["--update-rec", "rec-1", "--status", "closed", "--closure-verdict", "superseded"]
    argv += ["--closure-approval-ref", "chat-ok-1"]
    with (
        patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=reader_rec_row(id="rec-1")),
        patch("scripts.ops_data_portal._ducklake_write", return_value={"ok": True}) as write,
        patch("scripts.ops_data_portal._sync_table"),
    ):
        assert main(argv) == 0
    write.assert_called_once()
    assert "approval_ref=chat-ok-1" in json.dumps(write.call_args, default=str)
