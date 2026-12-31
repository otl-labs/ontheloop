"""rec-5501's acceptance and the ci.yml wiring of the batch vehicle (PLAN-batched-main-validate-vehicle)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

import scripts.checks._common as common
from scripts.ci import batch_range, push_scope
from scripts.ci.deploy_gate import FULL_TIER_JOB, FULL_TIER_STEP, Git

CI_YML = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _ci() -> dict[str, Any]:
    return yaml.safe_load(CI_YML.read_text(encoding="utf-8"))


def _git(root: Path, *args: str) -> str:
    env = {**_ENV, "PATH": "/usr/bin:/bin"}
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True, env=env).stdout.strip()


def _chain(root: Path) -> list[str]:
    """c0..c4: c2 touches src/, c3 and c4 only docs/plans/; origin/main is the tip."""
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    shas = []
    for i, rel in enumerate(["src/a.py", "src/b.py", "src/c.py", "docs/plans/d.yaml", "docs/plans/e.yaml"]):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(f"x = {i}\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", f"c{i}")
        shas.append(_git(root, "rev-parse", "HEAD"))
    _git(root, "update-ref", "refs/remotes/origin/main", shas[-1])
    return shas


class _Api:
    """c1 started; c2 and c3 were cancelled while pending (no runner, no steps); c0 and c4 have no run."""

    def __init__(self, shas: list[str]) -> None:
        self.shas = shas

    def get(self, path: str) -> Any:
        if path.startswith("commits/"):
            return []
        if "head_sha=" in path:
            sha = path.split("head_sha=")[1].split("&")[0]
            if "event=push" in path and sha in self.shas[1:4]:
                return {"workflow_runs": [{"id": self.shas.index(sha), "head_sha": sha, "run_attempt": 1}]}
            return {"workflow_runs": []}
        n = int(path.split("/")[2])
        if n == 1:
            step = {"name": FULL_TIER_STEP, "status": "completed", "conclusion": "success"}
            return {"jobs": [{"name": FULL_TIER_JOB, "conclusion": "success", "runner_id": 7, "steps": [step]}]}
        return {"jobs": [{"name": FULL_TIER_JOB, "conclusion": "cancelled", "runner_id": None, "steps": []}]}


def _group_for(attempt: str) -> str:
    expr = _ci()["jobs"]["main-validate"]["concurrency"]["group"]
    match = re.fullmatch(r"\$\{\{ github\.run_attempt == '1' && '([^']+)' \|\| (.+) \}\}", expr)
    assert match, expr
    return match.group(1) if attempt == "1" else match.group(2)


def test_batched_push_validates_prev_to_head_in_one_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mv = _ci()["jobs"]["main-validate"]
    assert _group_for("1") == "main-pipeline" == batch_range.GROUP
    assert mv["concurrency"]["cancel-in-progress"] is False and mv["concurrency"]["queue"] == "single"
    steps = mv["steps"]
    names = [s.get("name") or s.get("uses") for s in steps]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert names[1] == "Resolve batch range" and steps[1]["id"] == "range"
    assert names.index("Resolve batch range") < names.index("Classify push scope")
    assert steps[1]["run"].startswith("PYTHONPATH=packages/ontheloop-py/src python3 -m scripts.ci.batch_range resolve --out ")
    classify = next(s for s in steps if s.get("name") == "Classify push scope")
    assert classify["env"]["BEFORE"] == "${{ steps.range.outputs.prev }}"

    shas = _chain(tmp_path)
    rec = batch_range.resolve(_Api(shas), Git(str(tmp_path)), shas[4], 0.0)
    assert rec["prev"] == shas[1] and rec["commits"] == [shas[2], shas[3], shas[4]]
    plans_only, _ = push_scope.classify(rec["prev"], shas[4], "", str(tmp_path))
    assert plans_only is False
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_BEFORE", shas[3])
    monkeypatch.setenv(common.FULL_TIER_PREV_ENV, rec["prev"])
    assert common.push_context_base(tmp_path) == shas[1]


def test_rerun_attempt_gets_its_own_group() -> None:
    rerun = _group_for("2")
    assert (
        rerun.startswith("format('main-pipeline-rerun-{0}-{1}'") and "github.run_id" in rerun and "github.run_attempt" in rerun
    )


def test_no_job_added_and_no_dispatch_trigger() -> None:
    doc = _ci()
    # rec-5502 is the plan that adds workflow_dispatch and edits both sets.
    assert set(doc["jobs"]) == {
        "pr-validate",
        "main-validate",
        "trailer-census",
        "trailer-acceptance-evaluate",
        "trailer-junit-verdict",
        "trailer-closure",
        "terraform-validate",
        "signal-green",
    }
    assert set(doc[True]) == {"push", "pull_request"}


def test_trailer_jobs_read_the_record() -> None:
    jobs = _ci()["jobs"]
    mv = jobs["main-validate"]
    upload = next(s for s in mv["steps"] if s.get("name") == "Upload full-tier range record")
    assert upload["with"]["name"] == batch_range.RECORD_ARTIFACT and upload["if"] == "always()"
    assert upload["with"]["overwrite"] is True
    assert mv["steps"].index(upload) == [s.get("id") for s in mv["steps"]].index("range") + 1
    for job in ("trailer-census", "trailer-closure"):
        down = next(s for s in jobs[job]["steps"] if s.get("name") == "Download full-tier range record")
        assert down["with"]["name"] == batch_range.RECORD_ARTIFACT and down.get("continue-on-error") is True
    census = next(s for s in jobs["trailer-census"]["steps"] if str(s.get("name", "")).startswith("Run trailer census"))
    assert batch_range.RECORD_ENV in census["env"]
    alarm = next(s for s in jobs["trailer-closure"]["steps"] if s.get("name") == "File batch alarms")
    assert alarm["continue-on-error"] is True and alarm["if"] == "always()"
    assert alarm["env"]["MAIN_VALIDATE_RESULT"] == "${{ needs.main-validate.result }}"
    assert alarm["env"]["PLANS_ONLY"] == "${{ needs.main-validate.outputs.plans_only }}"
    assert alarm["env"]["RUN_ATTEMPT"] == "${{ github.run_attempt }}"
    assert "main-validate" in jobs["trailer-closure"]["needs"]
    contract = yaml.safe_load((CI_YML.parents[2] / "docs/contracts/full-tier-range.yaml").read_text(encoding="utf-8"))
    assert sorted(mv["outputs"]) == sorted(contract["vehicle"]["job_outputs"])
