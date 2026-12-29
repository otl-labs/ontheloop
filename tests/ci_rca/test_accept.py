"""scripts/ci/ci_rca_accept.sh decides which run CI RCA works on; ci-rca.yml calls it before the second checkout."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "ci_rca_accept.sh"
REPO = "o/r"
_GH = """#!/usr/bin/env bash
echo "$*" >> "$GH_CALLS"
n=$(wc -l < "$GH_CALLS")
[ "$n" -gt "${GH_FAILS:-0}" ] || { echo "HTTP 502" >&2; exit 1; }
while [ $# -gt 0 ]; do [ "$1" != --jq ] || expr="$2"; shift; done
jq -r "$expr" "$GH_RUN"
"""


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        **{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "t"), ("EMAIL", "t@example.com"))},
    }
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    shas = {}
    for name in ("old", "tip"):
        _git(repo, "commit", "-q", "--allow-empty", "-m", name)
        shas[name] = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "side", shas["old"])
    _git(repo, "commit", "-q", "--allow-empty", "-m", "side")
    shas["side"] = _git(repo, "rev-parse", "HEAD")
    _git(repo, "tag", "main", shas["side"])
    _git(repo, "checkout", "-q", "--detach", shas["tip"])
    shas["absent"] = "0" * 39 + "1"
    return repo, shas


def _run(repo: Path, env: dict[str, str], run: dict | None = None, fails: int = 0) -> tuple[int, str, int]:
    work = repo.parent
    (work / "bin").mkdir(exist_ok=True)
    gh = work / "bin" / "gh"
    gh.write_text(_GH, encoding="utf-8")
    gh.chmod(0o755)
    calls = work / "calls"
    calls.write_text("", encoding="utf-8")
    (work / "run.json").write_text(json.dumps(run or {}), encoding="utf-8")
    full = {
        "PATH": f"{work / 'bin'}:{os.environ['PATH']}",
        "HOME": str(work),
        "GH_CALLS": str(calls),
        "GH_RUN": str(work / "run.json"),
        "GH_FAILS": str(fails),
        "CI_RCA_ACCEPT_WAIT": "0",
        "GITHUB_REPOSITORY": REPO,
        **env,
    }
    done = subprocess.run(["bash", str(SCRIPT)], cwd=repo, env=full, capture_output=True, text=True)
    return done.returncode, done.stdout, len(calls.read_text(encoding="utf-8").splitlines())


CASES: list[tuple[str, dict[str, str | None], bool]] = [
    ("tip of main", {}, True),
    ("older commit of main", {"sha": "old"}, True),
    ("scheduled", {"event": "schedule"}, True),
    ("started by hand", {"event": "workflow_dispatch"}, True),
    ("started by another workflow", {"event": "workflow_run"}, True),
    ("commit of another branch", {"sha": "side"}, False),
    ("commit not in the clone", {"sha": "absent"}, False),
    ("name instead of a commit id", {"sha": "main"}, False),
    ("short commit id", {"sha": "deadbee"}, False),
    ("no commit id", {"sha": None}, False),
    ("other branch", {"branch": "side"}, False),
    ("branch that starts with main", {"branch": "main2"}, False),
    ("no branch", {"branch": None}, False),
    ("pull request", {"event": "pull_request"}, False),
    ("pull request target", {"event": "pull_request_target"}, False),
    ("no event", {"event": None}, False),
    ("other head repository", {"head_repository": "x/r"}, False),
    ("no head repository", {"head_repository": None}, False),
    ("other repository", {"repository": "x/r"}, False),
]


@pytest.mark.parametrize("start", ["automatic", "manual"])
@pytest.mark.parametrize(("name", "change", "accepted"), CASES, ids=[c[0] for c in CASES])
def test_decision_table(
    tree: tuple[Path, dict[str, str]], start: str, name: str, change: dict[str, str | None], accepted: bool
) -> None:
    repo, shas = tree
    f: dict[str, str | None] = {"event": "push", "branch": "main", "sha": "tip", "repository": REPO, "head_repository": REPO}
    f.update(change)
    sha = shas.get(f["sha"] or "", f["sha"])
    env = {
        "GITHUB_EVENT_NAME": "workflow_run",
        "RUN_EVENT": f["event"] or "",
        "RUN_BRANCH": f["branch"] or "",
        "RUN_SHA": sha or "",
        "RUN_REPOSITORY": f["repository"] or "",
        "RUN_HEAD_REPOSITORY": f["head_repository"] or "",
    }
    code, out, calls = _run(repo, env)
    assert calls == 0
    if start == "manual":
        automatic = out
        run = {
            "event": f["event"],
            "head_branch": f["branch"],
            "head_sha": sha,
            "repository": {"full_name": f["repository"]},
            "head_repository": {"full_name": f["head_repository"]} if f["head_repository"] else None,
        }
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main", "RUN_ID": "7"}
        code, out, calls = _run(repo, env, run)
        assert calls == 1
        assert out == automatic
    assert code == (0 if accepted else 1), out
    assert ("::error::" in out) is not accepted


def _good_run(shas: dict[str, str]) -> dict:
    repo = {"full_name": REPO}
    return {"event": "push", "head_branch": "main", "head_sha": shas["tip"], "repository": repo, "head_repository": repo}


@pytest.mark.parametrize(
    ("change", "calls"),
    [
        ({"GITHUB_REF": "refs/tags/main"}, 0),
        ({"GITHUB_REF": "refs/heads/side"}, 0),
        ({"GITHUB_REF": ""}, 0),
        ({"RUN_ID": ""}, 0),
        ({"RUN_ID": "7a"}, 0),
        ({"RUN_ID": "7\n8"}, 0),
        ({"GITHUB_EVENT_NAME": "push"}, 0),
        ({"GITHUB_EVENT_NAME": ""}, 0),
        ({"GITHUB_REPOSITORY": ""}, 0),
    ],
)
def test_manual_start_needs_main_and_a_numeric_id(
    tree: tuple[Path, dict[str, str]], change: dict[str, str], calls: int
) -> None:
    repo, shas = tree
    env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main", "RUN_ID": "7", **change}
    assert _run(repo, env, _good_run(shas))[::2] == (1, calls)


@pytest.mark.parametrize(("fails", "code", "calls"), [(2, 0, 3), (3, 1, 3)])
def test_manual_read_is_tried_three_times(tree: tuple[Path, dict[str, str]], fails: int, code: int, calls: int) -> None:
    repo, shas = tree
    env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main", "RUN_ID": "7"}
    assert _run(repo, env, _good_run(shas), fails)[::2] == (code, calls)


def test_manual_start_reads_fields_only_from_the_run(tree: tuple[Path, dict[str, str]]) -> None:
    repo, shas = tree
    env = {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "RUN_ID": "7",
        "RUN_EVENT": "push",
        "RUN_BRANCH": "main",
        "RUN_SHA": shas["tip"],
        "RUN_REPOSITORY": REPO,
        "RUN_HEAD_REPOSITORY": REPO,
    }
    assert _run(repo, env, {**_good_run(shas), "head_sha": shas["side"]})[0] == 1
