"""The merge gate sorts plan from code by the project's plans role, not by a fixed path (rec-8061)."""

from __future__ import annotations

import functools
from pathlib import Path

import pytest

from ontheloop.paths import resolve, role_rel, roles
from scripts.ci import push_scope
from scripts.session import merge_checks as mc
from tests.fixtures import merge_overlap_repos as fx
from tests.fixtures.project_root import make_fixture_project

PLANS_ROW = "  plans: {root: project, path: docs/plans/, required: true}"
MOVED_ROW = "  plans: {root: project, path: work/plans/, required: true}"
MOVED, OLD = "work/plans/PLAN-x.yaml", "docs/plans/PLAN-x.yaml"
CRITIC = "persona-verdict/plan_critic"


def _moved_table() -> str:
    text = (fx.REAL_ROOT / roles.ROLES_REL).read_text(encoding="utf-8")
    assert PLANS_ROW in text
    return text.replace(PLANS_ROW, MOVED_ROW)


def test_pr_class_reads_the_plans_role(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "roles.yaml").write_text(_moved_table(), encoding="utf-8")
    (tables / "files.yaml").write_bytes((fx.REAL_ROOT / fx.FILES_REL).read_bytes())
    moved = resolve(make_fixture_project(tmp_path), tables=tables)
    with monkeypatch.context() as patched:
        patched.setattr(mc, "role_rel", functools.partial(role_rel, paths=moved))
        for sort in (mc.pr_class, mc.persona_class):
            assert sort([MOVED]) == "plan"
            assert sort([OLD]) == "code"
            assert sort([MOVED, "scripts/a.py"]) == "code"
            assert sort([]) == "code" and sort(None) == "code"
    for sort in (mc.pr_class, mc.persona_class):
        assert sort([OLD]) == "plan" and sort([MOVED]) == "code"
        assert sort([MOVED], "work/plans/") == "plan" and sort([OLD], "work/plans/") == "code"
        assert sort([MOVED], "work/plans") == "plan" and sort(["work/plansible.py"], "work/plans") == "code"
        assert sort(path for path in [OLD]) == "plan"


def test_pr_class_agrees_with_the_push_classifier_here() -> None:
    for changed in ({OLD}, {OLD, "scripts/a.py"}, {"other/docs/plans/x.yaml"}, {"docs/plansx"}, set(), None):
        assert (mc.pr_class(changed) == "plan") is push_scope.confined_to_plans(changed)


@pytest.fixture
def gate(tmp_path: Path) -> tuple[fx.Fixture, Path]:
    f = fx.Fixture(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    fx.install_project(project)
    fx.git(project, "init", "-b", "main")
    fx.git(project, "remote", "add", "origin", f.origin_url)
    f.set_github_identity(project)
    f.app_id = fx.VERDICT_APP_ID
    f.set_verdict_source("plan_critic", "actions")
    return f, project


def _merge(f: fx.Fixture, project: Path, number: int, rel: str, cwd: Path) -> tuple[int, str]:
    sha = f.branch_pr(number, rel, "x\n", name=f"pr{number}")
    f.set_checks(sha, f.green_runs(fx.VERDICT_APP_ID))
    done = fx.run_shim(project, fx.merge_payload(number, expectedHeadSha=sha), cwd=cwd)
    return done.returncode, done.stderr


def test_the_hook_asks_the_project_it_guards(gate: tuple[fx.Fixture, Path], tmp_path: Path) -> None:
    f, project = gate
    (project / roles.ROLES_REL).write_text(_moved_table(), encoding="utf-8")
    elsewhere = make_fixture_project(tmp_path / "elsewhere")
    for cwd in (tmp_path, elsewhere):
        number = 1 if cwd == tmp_path else 3
        code, said = _merge(f, project, number, MOVED.replace("x", str(number)), cwd)
        assert code == 2 and CRITIC in said, said
        assert _merge(f, project, number + 1, OLD.replace("x", str(number)), cwd) == (0, "")


@pytest.mark.parametrize("fault", ["no-role", "broken-table"])
def test_the_hook_refuses_when_the_plans_folder_cannot_be_read(
    gate: tuple[fx.Fixture, Path], tmp_path: Path, fault: str
) -> None:
    f, project = gate
    text = _moved_table().replace(MOVED_ROW + "\n", "") if fault == "no-role" else "roles: ["
    (project / roles.ROLES_REL).write_text(text, encoding="utf-8")
    code, said = _merge(f, project, 1, "src/code.py", tmp_path)
    assert code == 2 and "the plans folder could not be read" in said, said
