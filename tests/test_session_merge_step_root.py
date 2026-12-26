"""merge_step.py judges the project at --root, by the plans folder each ref's own role table names (rec-6989)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import paths
from scripts.paths.roles import ROLES_REL
from scripts.session import merge_step as ms
from tests.fixtures import merge_step_repos as fx

SLUG = "demo"
BUNDLED = ["rec-1", "rec-2"]
MODES = ["premerge", "readback", "recover"]


@pytest.fixture
def outside(tmp_path, monkeypatch) -> Path:
    """The caller stands in a folder that is in no project."""
    folder = tmp_path / "outside"
    folder.mkdir()
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def merged(tmp_path, monkeypatch, outside) -> tuple[Path, str]:
    """A repository whose main holds a merged build, and the merge's sha."""
    repo = fx.make_pr_branch(tmp_path, monkeypatch, SLUG, BUNDLED)
    fx.git(repo, "checkout", "main")
    fx.git(repo, "merge", "--ff-only", "feature")
    fx.push_main(repo)
    return repo, fx.git(repo, "rev-parse", "HEAD")


def _run(mode: str, repo: Path, sha: str = "HEAD", slug: str = SLUG) -> int:
    """The command on `repo`; premerge judges HEAD with HEAD's own message, the others judge `sha`."""
    message = fx.message_file(repo.parent, fx.head_message(repo))
    rest = ["--message-file", str(message)] if mode == "premerge" else ["--sha", sha]
    return ms.main([mode, "--slug", slug, "--root", str(repo), *rest])


@pytest.mark.parametrize("mode", MODES)
def test_the_given_root_is_the_running_project_for_the_whole_command(merged, monkeypatch, mode):
    repo, _ = merged
    seen: list[Path] = []
    monkeypatch.setattr(ms, f"cmd_{mode}", lambda args: seen.append(paths.current().project_root) or 0)
    assert _run(mode, repo) == 0 and seen == [repo]
    with pytest.raises(paths.ProjectRootNotFound):
        paths.current()


def test_premerge_passes_from_outside_any_project(tmp_path, monkeypatch, outside):
    assert _run("premerge", fx.make_pr_branch(tmp_path, monkeypatch, SLUG, [])) == 0


def test_a_root_without_a_project_file_exits_two(outside, capsys):
    with pytest.raises(SystemExit) as stop:
        ms.main(["readback", "--slug", SLUG, "--root", str(outside), "--sha", "x"])
    assert stop.value.code == 2 and f"argument project root {outside}" in capsys.readouterr().err


@pytest.mark.parametrize("table", [None, "roles: [\n"], ids=["no-table", "unreadable-table"])
def test_a_ref_without_a_usable_table_uses_the_default_place(merged, table):
    repo, _ = merged
    if table is not None:
        fx.commit_file(repo, ROLES_REL, table)
    plan = ms.plan_at("HEAD", SLUG, repo)
    assert plan is not None and plan["bundled_recommendations"] == BUNDLED


def test_a_merge_from_before_the_move_is_read_at_its_own_place(merged, capsys):
    repo, sha = merged
    fx.move_plans(repo)
    assert _run("readback", repo, sha) == 0
    assert f"READBACK OK {sha} recs=['rec-1', 'rec-2']" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["premerge", "readback"])
def test_a_missing_plan_names_the_place_it_was_looked_for(merged, capsys, mode):
    assert _run(mode, merged[0], slug="ghost") == 2
    assert f"{mode.upper()} ERROR no readable docs/plans/PLAN-ghost.yaml at HEAD" in capsys.readouterr().out


@pytest.mark.parametrize("mode", MODES)
def test_moved_plans_are_refused_not_passed_on_nothing(merged, capsys, mode):
    repo, _ = merged
    fx.move_plans(repo)
    sha = fx.git(repo, "rev-parse", "HEAD")
    with patch.object(ms, "_fetch_rows") as rows:
        assert _run(mode, repo, sha) == 2
    rows.assert_not_called()
    out = capsys.readouterr().out
    where = "HEAD" if mode == "premerge" else sha
    assert f"{mode.upper()} ERROR {where} keeps the plan at docs/plans2/PLAN-demo.yaml" in out
    assert "read only docs/plans/PLAN-demo.yaml" in out
