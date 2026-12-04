"""Awaiting-proof preflight bucket: listing, due dates, overdue, proof states, error paths and orient wiring."""

from __future__ import annotations

import os
import subprocess
from datetime import date
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts.preflight import awaiting_proof as m

REPO = Path(__file__).resolve().parents[3]
TODAY = date(2026, 12, 10)


def git(root: Path, *args: str, when: str | None = None) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    if when:
        env["GIT_COMMITTER_DATE"] = when
        env["GIT_AUTHOR_DATE"] = when
    out = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def plan_text(declared: bool, gated: bool = True) -> str:
    steps = [{"step": 1, "action": "a"}, {"step": 2, "action": "b"}]
    if gated:
        steps[0]["after_merge_due_days"] = 3
        steps[1]["after_merge_due_days"] = 10
    return yaml.safe_dump({"slug": "x", "implementation_declared": declared, "verification_plan": steps})


def commit(root: Path, message: str, when: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message, when=when)
    return git(root, "rev-parse", "HEAD")


def make_plan(root: Path, slug: str, when: str, declared: bool = True, gated: bool = True) -> str:
    path = root / "docs" / "plans" / f"PLAN-{slug}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(plan_text(False, gated), encoding="utf-8")
    commit(root, f"plan {slug}", when)
    if declared:
        path.write_text(plan_text(True, gated), encoding="utf-8")
        return commit(root, f"build {slug}", when)
    return ""


def write_proof(root: Path, slug: str, merge: str, rows: list[dict], when: str = "2026-12-02T00:00:00+00:00") -> None:
    path = root / "docs" / "plans" / "proof" / f"{slug}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"plan": slug, "implementation_merge": merge, "rows": rows}), encoding="utf-8")
    commit(root, f"proof {slug}", when)


def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "README").write_text("x", encoding="utf-8")
    commit(tmp_path, "init", "2026-11-01T00:00:00+00:00")
    return tmp_path


def test_declared_plan_without_proof_is_listed_with_due_dates(tmp_path):
    root = repo(tmp_path)
    make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    out = m.preflight_bucket(root, TODAY)
    assert out["plans"] == [
        {
            "slug": "alpha",
            "merged_at": "2026-12-01",
            "steps": [
                {"step": 1, "due": "2026-12-04", "overdue": True, "result": None, "rec": None},
                {"step": 2, "due": "2026-12-11", "overdue": False, "result": None, "rec": None},
            ],
        }
    ]


def test_overdue_step_is_marked_and_counted(tmp_path):
    root = repo(tmp_path)
    make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    make_plan(root, "beta", "2026-12-09T10:00:00+00:00")
    out = m.preflight_bucket(root, TODAY)
    assert out["overdue"] == 1
    assert [p["slug"] for p in out["plans"]] == ["alpha", "beta"]


def test_fail_and_unproven_rows_are_listed_with_their_rec(tmp_path):
    root = repo(tmp_path)
    flip = make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    write_proof(
        root, "alpha", flip, [{"step": 1, "result": "FAIL", "rec": "rec-1"}, {"step": 2, "result": "UNPROVEN", "rec": "rec-2"}]
    )
    steps = m.preflight_bucket(root, TODAY)["plans"][0]["steps"]
    assert [(s["step"], s["result"], s["rec"]) for s in steps] == [(1, "FAIL", "rec-1"), (2, "UNPROVEN", "rec-2")]


def test_all_pass_plan_is_dropped(tmp_path):
    root = repo(tmp_path)
    flip = make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    write_proof(root, "alpha", flip, [{"step": 1, "result": "PASS"}, {"step": 2, "result": "PASS"}])
    assert m.preflight_bucket(root, TODAY) == {"plans": [], "overdue": 0}


def test_pass_row_is_not_listed_when_another_step_waits(tmp_path):
    root = repo(tmp_path)
    flip = make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    write_proof(root, "alpha", flip, [{"step": 1, "result": "PASS"}])
    assert [s["step"] for s in m.preflight_bucket(root, TODAY)["plans"][0]["steps"]] == [2]


def test_undeclared_or_ungated_plan_is_not_listed(tmp_path):
    root = repo(tmp_path)
    make_plan(root, "undeclared", "2026-12-01T10:00:00+00:00", declared=False)
    make_plan(root, "ungated", "2026-12-01T10:00:00+00:00", gated=False)
    assert m.preflight_bucket(root, TODAY) == {"plans": [], "overdue": 0}


def test_proof_implementation_merge_is_the_due_base(tmp_path):
    root = repo(tmp_path)
    make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    early = git(root, "rev-parse", "HEAD~1")
    write_proof(root, "alpha", early, [])
    assert m.preflight_bucket(root, TODAY)["plans"][0]["merged_at"] == "2026-12-01"
    other = make_plan(root, "beta", "2026-12-08T10:00:00+00:00")
    write_proof(root, "beta", git(root, "rev-parse", other + "~1"), [], when="2026-12-09T00:00:00+00:00")
    by = {p["slug"]: p for p in m.preflight_bucket(root, TODAY)["plans"]}
    assert by["beta"]["merged_at"] == "2026-12-08"


def test_unresolvable_base_gives_null_dates(tmp_path):
    root = repo(tmp_path)
    make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    write_proof(root, "alpha", "0" * 40, [])
    plan = m.preflight_bucket(root, TODAY)["plans"][0]
    assert plan["merged_at"] is None
    assert all(s["due"] is None and s["overdue"] is None for s in plan["steps"])


def test_unreadable_proof_is_listed_with_an_error(tmp_path):
    root = repo(tmp_path)
    make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
    path = root / "docs" / "plans" / "proof" / "alpha.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("a: [unclosed", encoding="utf-8")
    commit(root, "bad proof", "2026-12-02T00:00:00+00:00")
    plan = m.preflight_bucket(root, TODAY)["plans"][0]
    assert plan["steps"] == [] and "unreadable" in plan["error"]


def test_bucket_never_raises(tmp_path):
    with patch.object(m, "_entry", side_effect=RuntimeError("boom")):
        root = repo(tmp_path)
        make_plan(root, "alpha", "2026-12-01T10:00:00+00:00")
        assert m.preflight_bucket(root, TODAY) == {"error": "RuntimeError: boom"}


def test_conftest_stubs_the_bucket_for_main_integration_modules():
    text = (REPO / "tests/session/preflight/conftest.py").read_text(encoding="utf-8")
    assert '"scripts.preflight.awaiting_proof.preflight_bucket"' in text
    assert '("test_awaiting_proof", "test_yaml_parse_budget")' in text


def test_orient_skill_names_and_renders_the_bucket():
    text = (REPO / ".claude/skills/orient/SKILL.md").read_text(encoding="utf-8")
    assert "`awaiting_proof`" in text
    assert "Awaiting post-merge proof" in text and "OVERDUE" in text
    assert "Awaiting-proof list degraded" in text
