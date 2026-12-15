"""A proof merge stamps its plan's implementation merge as the fix commit (docs/contracts/post-merge-proof.yaml);
every other merge stamps itself; a gated plan's rec named off its first all-PASS proof merge stays open.
Real fixture repo for the plan and proof reads; only the warehouse boundary is stubbed."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from scripts.ops_portal.ci_rca_lifecycle import close_recs_from_trailer
from tests.fixtures import proof_repos as pr
from tests.fixtures.portal_project import use_project_at


@pytest.fixture
def merges(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    proof = pr.commit(repo, "proof")
    with (
        use_project_at(repo),
        patch("scripts.ops_portal.ci_rca_lifecycle.closure_stamps_applicable", return_value=True),
        patch("scripts.ops_data_portal.update_rec", return_value=True) as update,
        patch("scripts.ops_portal.ci_rca_lifecycle.stamp_fixed_by_sha") as stamp,
    ):
        yield {"build": build, "proof": proof, "update": update, "stamp": stamp}


def _close(ids, sha, changed, cache=None):
    cache = cache if cache is not None else {i: {"status": "open"} for i in ids}
    with patch("scripts.ops_portal.ci_rca_lifecycle.changed_files", return_value=changed):
        return close_recs_from_trailer(ids, sha, "https://x/runs/1", cache)


def test_proof_merge_stamps_the_implementation_merge(merges):
    assert _close(["rec-1"], merges["proof"], {pr.PROOF, pr.ROADMAP}) == 0
    kwargs = merges["update"].call_args.kwargs
    assert kwargs["closure_fix_sha"] == merges["build"] and kwargs["closing_sha"] == merges["proof"]


def test_other_merges_stamp_their_own_sha(merges):
    assert _close(["rec-2"], merges["build"], {"src.py"}) == 0
    kwargs = merges["update"].call_args.kwargs
    assert kwargs["closure_fix_sha"] == merges["build"] == kwargs["closing_sha"]


def test_ci_rca_rec_final_fixed_by_sha_is_the_implementation_merge(merges):
    assert _close(["rec-1"], merges["proof"], {pr.PROOF}, {"rec-1": {"status": "open", "source": "ci_rca"}}) == 0
    merges["stamp"].assert_called_once_with("rec-1", merges["build"], profile=None)


def test_misplaced_trailer_on_a_gated_rec_leaves_it_open(merges, capsys):
    assert _close(["rec-1"], merges["build"], {"src.py", pr.PLAN}) == 0
    merges["update"].assert_not_called()
    out = capsys.readouterr().out
    assert "PROOF-GATED" in out and "rec-1 left OPEN" in out
