"""Coverage mirror of scripts/session/merge_step_proof.py: premerge, readback and recover for proof-gated plans,
driven through merge_step's verbs (fake reader)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts.session import merge_step as ms
from scripts.session import merge_step_proof as msp
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import proof_repos as pr


def _readback(repo: Path, sha: str) -> int:
    return ms.main(["readback", "--slug", pr.SLUG, "--root", str(repo), "--sha", sha])


def _premerge(repo: Path, tmp_path: Path, message: str) -> int:
    return ms.main(
        ["premerge", "--slug", pr.SLUG, "--root", str(repo), "--message-file", str(fx.message_file(tmp_path, message))]
    )


def _merged_proofs(tmp_path, monkeypatch, trailer="\n\nResolves: rec-1\n"):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_proof(repo, build, [pr.row(1, "UNPROVEN")])
    unproven = pr.commit(repo, "proof 1")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    passed = pr.commit(repo, f"proof 2{trailer}")
    fx.push_main(repo)
    return repo, build, unproven, passed


def _branch_with_proof(tmp_path, monkeypatch, rows):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo, "proof")
    pr.write_proof(repo, build, rows)
    pr.commit(repo, "proof")
    return repo


def test_expected_set_is_empty_on_a_gated_build_merge(tmp_path, monkeypatch, capsys):
    repo, build, unproven, _ = _merged_proofs(tmp_path, monkeypatch)
    assert _readback(repo, build) == 0
    assert f"READBACK OK {build} recs=[]" in capsys.readouterr().out
    assert _readback(repo, unproven) == 0


def test_expected_set_is_bundled_on_the_first_all_pass_proof_merge(tmp_path, monkeypatch, capsys):
    repo, _, unproven, passed = _merged_proofs(tmp_path, monkeypatch)
    assert _readback(repo, passed) == 0
    assert f"READBACK OK {passed} recs=['rec-1']" in capsys.readouterr().out
    assert msp.expected({"slug": pr.SLUG}, repo, "HEAD", "HEAD") == []


def test_premerge_refuses_an_open_row_whose_rec_is_not_open(tmp_path, monkeypatch, capsys):
    repo = _branch_with_proof(tmp_path, monkeypatch, [pr.row(1, "UNPROVEN")])
    with patch.object(ms, "_fetch_rows", return_value=[{"id": "rec-9", "status": "closed"}]):
        assert _premerge(repo, tmp_path, "proof\n") == 1
    assert "PREMERGE PROOF rec-9 is not open" in capsys.readouterr().out
    with patch.object(ms, "_fetch_rows", return_value=[{"id": "rec-9", "status": "open"}]):
        assert _premerge(repo, tmp_path, "proof\n") == 0


def test_premerge_refuses_when_the_reader_is_unreachable(tmp_path, monkeypatch, capsys):
    repo = _branch_with_proof(tmp_path, monkeypatch, [pr.row(1, "UNPROVEN")])
    with patch.object(ms, "_fetch_rows", side_effect=RuntimeError("down")):
        assert _premerge(repo, tmp_path, "proof\n") == 1
    assert "reader unavailable (proof row): down" in capsys.readouterr().out


def test_premerge_of_an_ungated_plan_makes_no_reader_call(tmp_path, monkeypatch):
    repo, _ = pr.make_built_repo(tmp_path, monkeypatch, gated=False)
    fetch = MagicMock()
    plan = pr.plan_mapping(declared=True, gated=False)
    assert msp.premerge_refusals(plan, repo, "HEAD", "HEAD", fetch) == []
    gated_clean = pr.plan_mapping(declared=True)
    assert msp.premerge_refusals(gated_clean, repo, "HEAD", "HEAD", fetch) == []
    fetch.assert_not_called()


def test_premerge_refuses_an_undeclared_gated_build(tmp_path, monkeypatch, capsys):
    fx.clear_ci_env(monkeypatch)
    repo = fx.make_repo(tmp_path)
    pr.write_plan(repo, declared=False)
    pr.commit(repo, "plan")
    fx.push_main(repo)
    fx.branch(repo, "build")
    fx.write(repo, "src.py", "x = 1\n")
    pr.commit(repo, "code without declaring")
    assert _premerge(repo, tmp_path, "build\n") == 1
    out = capsys.readouterr().out
    assert "PREMERGE UNDECLARED demo" in out and "('Before the first push' item 3)" in out


def test_premerge_of_a_gated_declaring_diff_requires_open_bundled_recs(tmp_path, monkeypatch, capsys):
    fx.clear_ci_env(monkeypatch)
    repo = fx.make_repo(tmp_path)
    pr.write_plan(repo, declared=False)
    pr.commit(repo, "plan")
    fx.push_main(repo)
    fx.branch(repo, "build")
    fx.write(repo, "src.py", "x = 1\n")
    pr.write_plan(repo, declared=True)
    pr.commit(repo, "build")
    with patch.object(ms, "_fetch_rows", return_value=[{"id": "rec-1", "status": "closed"}]):
        assert _premerge(repo, tmp_path, "build\n") == 1
    assert "PREMERGE PROOF rec-1 is not open (bundled" in capsys.readouterr().out
    with patch.object(ms, "_fetch_rows", return_value=[{"id": "rec-1", "status": "open"}]):
        assert _premerge(repo, tmp_path, "build\n") == 0


def test_recover_accepts_the_first_all_pass_proof_merge(tmp_path, monkeypatch, capsys):
    repo, build, unproven, passed = _merged_proofs(tmp_path, monkeypatch, trailer="\n")
    assert msp.recover_admits(pr.SLUG, passed, repo)
    assert not msp.recover_admits(pr.SLUG, unproven, repo)
    argv = ["recover", "--slug", pr.SLUG, "--root", str(repo)]
    with patch.object(ms, "_fetch_rows", side_effect=RuntimeError("down")):
        assert ms.main([*argv, "--sha", passed]) == 2
    out = capsys.readouterr().out
    assert "RECOVER rec reader unavailable" in out
    assert ms.main([*argv, "--sha", unproven]) == 2
    assert "is not the merge that flipped" in capsys.readouterr().out
    assert ms.main([*argv, "--sha", build]) == 2
    assert "reports no missing recs" in capsys.readouterr().out


def test_premerge_ok_prints_each_refusal_and_reports_the_verdict(tmp_path, monkeypatch, capsys):
    repo = _branch_with_proof(tmp_path, monkeypatch, [pr.row(1, "UNPROVEN")])
    plan = pr.plan_mapping(declared=True)
    closed = MagicMock(return_value=[{"id": "rec-9", "status": "closed"}])
    assert msp.premerge_ok(plan, repo, "main", "HEAD", closed) is False
    assert "PREMERGE PROOF rec-9 is not open" in capsys.readouterr().out
    opened = MagicMock(return_value=[{"id": "rec-9", "status": "open"}])
    assert msp.premerge_ok(plan, repo, "main", "HEAD", opened) is True
