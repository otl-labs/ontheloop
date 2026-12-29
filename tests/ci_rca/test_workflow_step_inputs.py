"""ci-rca.yml's steps take their values from env, and run in the order the accepted run needs."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ci_rca import smoke
from scripts.ci_rca.range_context import RANGE_JSON

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _jobs(name: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


RCA: list[dict[str, Any]] = _jobs("ci-rca.yml")["rca"]["steps"]
SMOKE: list[dict[str, Any]] = _jobs("ci-rca-smoke.yml")["smoke"]["steps"]


def _index(steps: list[dict[str, Any]], ident: str) -> int:
    return next(i for i, s in enumerate(steps) if ident in (s.get("id"), s.get("name")))


@pytest.mark.parametrize("workflow", ["ci-rca.yml", "ci-rca-smoke.yml"])
def test_run_bodies_take_their_values_from_env(workflow: str) -> None:
    offenders = [
        f"{job}::{step.get('id') or step.get('name')}"
        for job, spec in _jobs(workflow).items()
        for step in spec["steps"]
        if "${{" in step.get("run", "")
    ]
    assert offenders == []


@pytest.mark.parametrize("steps", [RCA, SMOKE], ids=["ci-rca", "smoke"])
def test_every_name_a_run_body_reads_is_set(steps: list[dict[str, Any]]) -> None:
    builtin = {"GITHUB_OUTPUT", "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_WORKSPACE", "PIPESTATUS"}
    for step in steps:
        body = "\n".join(ln for ln in step.get("run", "").splitlines() if not ln.strip().startswith("#"))
        read = set(re.findall(r"\$\{?([A-Z][A-Z0-9_]+)", body))
        local = set(re.findall(r"\b([A-Z][A-Z0-9_]+)=", body)) | set(re.findall(r"\bfor ([A-Z]+) in", body))
        local |= {w for m in re.findall(r"\bread -ra ([A-Z_]+)", body) for w in [m]}
        assert read - local - set(step.get("env", {})) - builtin == set(), step.get("name")


def test_the_run_is_accepted_before_its_commit_is_used() -> None:
    accept = _index(RCA, "accept")
    assert RCA[accept]["run"] == "bash scripts/ci/ci_rca_accept.sh"
    assert "if" not in RCA[accept] and "continue-on-error" not in RCA[accept]
    assert RCA[accept]["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "RUN_ID": "${{ github.event.workflow_run.id || github.event.inputs.run_id }}",
        "RUN_EVENT": "${{ github.event.workflow_run.event }}",
        "RUN_BRANCH": "${{ github.event.workflow_run.head_branch }}",
        "RUN_SHA": "${{ github.event.workflow_run.head_sha }}",
        "RUN_REPOSITORY": "${{ github.event.workflow_run.repository.full_name }}",
        "RUN_HEAD_REPOSITORY": "${{ github.event.workflow_run.head_repository.full_name }}",
    }
    assert RCA[_index(RCA, "Checkout at failing commit")]["with"] == {
        "ref": "${{ github.event.workflow_run.head_sha || github.sha }}",
        "fetch-depth": 0,
        "persist-credentials": False,
    }
    assert RCA[0]["with"] == {"fetch-depth": 0, "persist-credentials": False}
    assert accept < _index(RCA, "Checkout at failing commit") < _index(RCA, "Set up Python")
    assert accept < _index(RCA, "Configure AWS credentials (OIDC -- branch role)")
    assert all("RUN_SHA" not in str(s.get("env")) for i, s in enumerate(RCA) if i != accept)


def test_steps_that_run_after_a_failure_need_an_accepted_run() -> None:
    late = [s for s in RCA if re.search(r"!cancelled\(\)|always\(\)|failure\(\)", s.get("if", ""))]
    direct = {s["id"] for s in late if "steps.accept.outcome == 'success'" in s["if"] and "id" in s}
    assert direct == {"fallback", "class_tally"}
    for ident in direct:
        condition = RCA[_index(RCA, ident)]["if"]
        assert condition.startswith("${{ !cancelled() && steps.accept.outcome == 'success' && hashFiles(")
        assert "true ||" not in condition and "|| true" not in condition
    assert {s.get("id") or s["name"] for s in late} - direct == {"mark_rca", "Capture agent telemetry"}
    assert (
        "(steps.rca_agent.outcome == 'success' || steps.fallback.outputs.marked == 'true')"
        in RCA[_index(RCA, "mark_rca")]["if"]
    )


@pytest.mark.parametrize("steps", [RCA, SMOKE], ids=["rca", "smoke"])
def test_checkouts_keep_no_credentials(steps: list[dict[str, Any]]) -> None:
    checkouts = [s for s in steps if s.get("uses", "").startswith("actions/checkout@")]
    assert checkouts and all(s["with"]["persist-credentials"] is False for s in checkouts)


@pytest.mark.parametrize("steps", [RCA, SMOKE], ids=["rca", "smoke"])
def test_agent_step_inputs(steps: list[dict[str, Any]]) -> None:
    agent, reference = _index(steps, "rca_agent"), _index(steps, "reference")
    assert reference == agent - 1
    assert steps[reference]["run"] == "bash scripts/ci/ci_rca_steps.sh reference"
    assert steps[reference].get("if") == steps[agent].get("if")
    assert not {"GH_TOKEN", "GITHUB_TOKEN"} & set(steps[agent]["env"])
    assert steps[agent]["env"]["CI_RCA_BUNDLE_EMIT_DIR"] == "/tmp/ci-rca-bundles"
    assert steps[agent]["env"]["S3_LOG_BUCKET"] == steps[_index(steps, "fallback")]["env"]["S3_LOG_BUCKET"]


def test_reference_patch_covers_the_failing_range() -> None:
    assert RCA[_index(RCA, "reference")]["env"] == {
        "CI_RCA_RANGE_PREV": RCA[_index(RCA, "evidence")]["env"]["CI_RCA_RANGE_PREV"],
        "CI_RCA_RANGE_HEAD": "${{ steps.meta.outputs.head_sha }}",
    }
    outcomes = RCA[_index(RCA, "fallback")]["env"]["STEP_OUTCOMES"]
    assert "reference=${{ steps.reference.outcome }}" in outcomes.split(" rca_agent=")[0]


def test_smoke_reference_range_is_in_the_clone() -> None:
    assert SMOKE[_index(SMOKE, "reference")]["env"] == {"CI_RCA_RANGE_PREV": "HEAD^"}
    checkouts = [s for s in SMOKE if s.get("uses", "").startswith("actions/checkout@")]
    assert len(checkouts) == 1 and checkouts[0]["with"]["fetch-depth"] >= 2


def test_smoke_agent_gets_a_range_file_and_the_real_note() -> None:
    assert RANGE_JSON in smoke._STAGE_TARGETS
    source = (ROOT / "scripts" / "ci_rca" / "range_context.py").read_text(encoding="utf-8")
    parts = re.search(r'f"( The commit range [^"]*)"\s*"([^"]*)"', source)
    assert parts
    note = (parts.group(1) + parts.group(2)).replace("{RANGE_JSON}", RANGE_JSON)
    assert SMOKE[_index(SMOKE, "rca_agent")]["env"]["RANGE_NOTE"] == note
    fixture = json.loads((ROOT / "tests/fixtures/ci_rca/smoke/range.json").read_text(encoding="utf-8"))
    assert set(fixture) == {"head", "prev", "range_status", "commits", "prs"}


def _git(cwd: Path, *args: str) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *who, *args], cwd=cwd, env=env, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    (path / "bin").mkdir(parents=True)
    venv = path / "bin" / "venv-python"
    venv.write_text('#!/usr/bin/env bash\necho "guidance: $*"\n', encoding="utf-8")
    venv.chmod(0o755)
    _git(path, "init", "-q", "-b", "main")
    for n in range(4):
        (path / f"f{n}.txt").write_text(f"line {n}\n" * (60_000 if n == 1 else 1), encoding="utf-8")
        _git(path, "add", f"f{n}.txt")
        _git(path, "commit", "-q", "-m", f"commit {n}")
    return path


def _reference(repo: Path, prev: str | None, head: str | None = None) -> tuple[int, dict[str, str]]:
    out = repo.parent / "out"
    out.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("CI_RCA_RANGE_")}
    env |= {k: v for k, v in {"CI_RCA_RANGE_PREV": prev, "CI_RCA_RANGE_HEAD": head}.items() if v is not None}
    script = ROOT / "scripts" / "ci" / "ci_rca_steps.sh"
    done = subprocess.run(["bash", str(script), "reference", str(out)], cwd=repo, env=env, capture_output=True, text=True)
    return done.returncode, {p.name: p.read_text(encoding="utf-8") for p in out.iterdir()}


@pytest.mark.parametrize(
    ("prev", "files"),
    [
        ("HEAD~2", {"f2.txt", "f3.txt"}),
        ("HEAD^", {"f3.txt"}),
        ("", {"f3.txt"}),
        (None, {"f3.txt"}),
        ("0" * 40, {"f3.txt"}),
        ("no-such-commit", {"f3.txt"}),
    ],
)
def test_reference_files(repo: Path, prev: str | None, files: set[str]) -> None:
    code, out = _reference(repo, prev)
    assert code == 0
    assert out["ci-rca-guidance.yaml"] == "guidance: -m scripts.ops_data_portal --guidance --source ci_rca\n"
    assert set(re.findall(r"^diff --git a/(\S+)", out["ci-rca-range.patch"], re.M)) == files
    assert out["ci-rca-range.patch"].index("changed") < out["ci-rca-range.patch"].index("diff --git")
    log = out["ci-rca-git-log.txt"]
    assert all(f" commit {n}\n" in log and f"f{n}.txt" in log for n in range(4))


@pytest.mark.parametrize(
    ("prev", "head", "files"),
    [
        ("HEAD~3", "HEAD~1", {"f1.txt", "f2.txt"}),
        ("HEAD^", "HEAD~1", {"f2.txt"}),
        ("no-such-commit", "HEAD~1", {"f2.txt"}),
        ("HEAD^", "", {"f3.txt"}),
        ("HEAD^", "0" * 40, {"f3.txt"}),
    ],
)
def test_reference_files_end_at_the_failing_commit(repo: Path, prev: str, head: str, files: set[str]) -> None:
    code, out = _reference(repo, prev, head)
    assert code == 0
    assert set(re.findall(r"^ (f\d\.txt) +\|", out["ci-rca-range.patch"], re.M)) == files
    assert ("f3.txt" in out["ci-rca-git-log.txt"]) == ("f3.txt" in files)


def test_long_patch_is_cut_and_says_so(repo: Path) -> None:
    code, out = _reference(repo, "HEAD~3")
    assert code == 0
    assert out["ci-rca-range.patch"].endswith("\n[cut at 400000 bytes]\n")
    assert len(out["ci-rca-range.patch"]) < 400_100
