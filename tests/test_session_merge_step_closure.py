"""scripts/session/merge_step_closure.py: the premerge preview of the Decision 186 closure obligation (rec-4088)."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.ops_portal import closure_gate
from scripts.ops_portal.closing_record_gate import holds_record_for
from scripts.session import merge_step as ms
from scripts.session import merge_step_closure as msc
from tests.fixtures import merge_step_repos as fx

SLUG = "demo"
NODE = "tests/test_fix.py::test_fix"
ESC = {"escape_class": "tier_misplaced"}


def _repo(tmp_path, monkeypatch, touch_test: bool = True) -> tuple[Path, str]:
    repo = fx.make_pr_branch(tmp_path, monkeypatch, SLUG, ["rec-1"])
    if touch_test:
        fx.commit_file(repo, "tests/test_fix.py", "def test_fix():\n    pass\n", "add test\n\nResolves: rec-1\n")
    base = fx.git(repo, "merge-base", "main", "HEAD")
    return repo, base


def _row(ctx: dict, status: str = "open") -> dict:
    return {"id": "rec-1", "status": status, "context_v2_json": json.dumps(ctx)}


def test_premerge_refuses_an_escape_classified_rec_with_no_stamp(tmp_path, monkeypatch, capsys) -> None:
    repo, _ = _repo(tmp_path, monkeypatch)
    monkeypatch.setattr(ms, "_fetch_rows", lambda ids: [_row(ESC)])
    monkeypatch.setattr(ms, "_preview", lambda *a, **k: True)
    msg = fx.message_file(tmp_path, fx.head_message(repo))
    assert ms.main(["premerge", "--slug", SLUG, "--root", str(repo), "--message-file", str(msg)]) == 1
    out = capsys.readouterr().out
    assert "PREMERGE CLOSURE-ARTIFACT rec-1 escape-classified" in out and "--closure-artifact pytest:" in out
    assert "--closure-waiver-category" in out


def test_already_closed_rec_is_never_retro_checked(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    assert msc.premerge_closure_refusals([_row(ESC, "closed")], msc.fix_touched(repo, base, "HEAD"), repo) == []


def test_fix_touched_git_failure_resolves_nothing(tmp_path, monkeypatch) -> None:
    repo, _ = _repo(tmp_path, monkeypatch)
    assert msc.fix_touched(repo, "0" * 40, "HEAD") is None
    ctx = ESC | {"closure_artifact": f"pytest:{NODE}"}
    assert msc.premerge_closure_refusals([_row(ctx)], None, repo) != []


def test_stamped_artifact_the_fix_diff_touches_passes(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    ctx = ESC | {"closure_artifact": f"pytest:{NODE}"}
    assert msc.premerge_closure_refusals([_row(ctx)], msc.fix_touched(repo, base, "HEAD"), repo) == []


def test_stamped_artifact_outside_the_fix_diff_is_refused(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    fx.commit_file(repo, "tests/test_old.py", "def test_old():\n    pass\n", "old")
    base = fx.git(repo, "rev-parse", "HEAD")
    fx.commit_file(repo, "other.txt", "x\n", "other")
    ctx = ESC | {"closure_artifact": "pytest:tests/test_old.py::test_old"}
    assert msc.premerge_closure_refusals([_row(ctx)], msc.fix_touched(repo, base, "HEAD"), repo) != []


def test_valid_waiver_passes(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    ctx = ESC | {"closure_waiver_category": "risk_accepted", "closure_waiver_reason": "proof"}
    assert msc.premerge_closure_refusals([_row(ctx)], msc.fix_touched(repo, base, "HEAD"), repo) == []


def test_rec_that_is_not_escape_classified_is_never_checked(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    assert msc.premerge_closure_refusals([_row({"x": 1}), {"id": "rec-2", "status": "open"}], None, repo) == []


def test_proof_merge_reads_its_build_merge_diff(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    build = fx.git(repo, "rev-parse", "HEAD")
    proof = "docs/plans/proofs/PLAN-demo.proof.yaml"
    monkeypatch.setattr(msc.proof_file, "fix_sha", lambda sha, changed, root: build)
    fx.commit_file(repo, "unrelated.txt", "u\n", "proof")
    touched = msc.fix_touched(repo, build, "HEAD")
    assert "tests/test_fix.py" in touched and proof not in touched


def test_reader_failure_does_not_refuse(tmp_path, monkeypatch, capsys) -> None:
    repo, _ = _repo(tmp_path, monkeypatch)

    def boom(ids):
        raise RuntimeError("no creds")

    monkeypatch.setattr(ms, "_fetch_rows", boom)
    msg = fx.message_file(tmp_path, fx.head_message(repo))
    assert ms.main(["premerge", "--slug", SLUG, "--root", str(repo), "--message-file", str(msg)]) == 0
    assert "PREMERGE CLOSURE-ARTIFACT unavailable" in capsys.readouterr().out


def test_artifact_resolves_in_agrees_with_resolve_closure_artifact(tmp_path, monkeypatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    head = fx.git(repo, "rev-parse", "HEAD")
    token = f"pytest:{NODE}"
    touched = closure_gate.changed_files(head, repo)
    assert (
        closure_gate.artifact_resolves_in(token, touched, repo)
        is closure_gate.resolve_closure_artifact(token, head, repo)
        is True
    )
    assert closure_gate.artifact_resolves_in(token, None, repo) is False
    assert closure_gate.artifact_resolves_in("rec-3132", touched, repo) is False
    assert closure_gate.obligation_met({}, None, repo) is True
    assert holds_record_for(None, "rec-1", "a") is False


def test_premerge_leg_reports_unavailable_and_passes_clean_rows(tmp_path, monkeypatch, capsys) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    assert msc.premerge_leg(None, repo, base, "HEAD") is True
    assert "unavailable" in capsys.readouterr().out
    assert msc.premerge_leg([_row({"x": 1})], repo, base, "HEAD") is True
    assert msc.premerge_leg([_row(ESC)], repo, base, "HEAD") is False
