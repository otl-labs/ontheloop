"""/plan opens the draft plan PR before the first decision scout round (rec-6351) and tries a plan's commands before a
critique push (rec-7913)."""

import re
import subprocess
from pathlib import Path

_PLAN_CMD = Path(".claude/commands/plan.md")


def _step6() -> str:
    text = _PLAN_CMD.read_text(encoding="utf-8")
    return text[text.index("## Step 6") : text.index("## Step 7")]


def test_draft_plan_pr_opens_before_the_first_decision_scout_round() -> None:
    step6 = _step6()
    branch_check = step6.index("run Step 7's branch check")
    first_write = step6.index("docs/plans/PLAN-{slug}.yaml")
    pr_open = step6.index("open the draft plan PR")
    dispatch = step6.index("Dispatch and handle verdicts")
    assert branch_check < first_write < pr_open < dispatch
    assert "on a clean pushed head" in step6[dispatch:]
    assert "name the tracked plan" in step6[dispatch:]
    assert "never a copy" in step6 and "`PERSONA_RESULT`" in step6
    assert "scratch" not in step6 and "/tmp/" not in step6


def _step8() -> str:
    text = _PLAN_CMD.read_text(encoding="utf-8")
    return text[text.index("## Step 8") : text.index("## Step 9")]


def _git(cwd: Path, *args: str) -> str:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", *identity, *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def test_planner_tries_ungraduated_commands_before_the_critique_push(tmp_path: Path) -> None:
    step8 = _step8()
    rule = step8.index("**Try the plan's commands before the push.**")
    assert rule < step8.index("git push -u origin HEAD")
    body = step8[rule : step8.index("After writing, commit to the branch")]
    for phrase in (
        "each pre-deploy command you wrote that is new or changed since the last round",
        "in a new plan leave out the `graduate` ones, which CI replays",
        "in one shell call with the commands",
        "Fix a command that passes, unless its step says why it already passes",
        "Skip one that starts `scripts.validate` or writes outside the clone",
        "its output is your claim, not proof",
    ):
        assert phrase in body, phrase

    recipe = re.search(r"```bash\n(.*?)```", body, re.DOTALL)
    assert recipe is not None
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "plan")
    (repo / "plan.yaml").write_text("slug: x\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "plan")
    probe = 'git fetch -q origin main && git diff --name-only origin/main...HEAD && test -f plan.yaml && echo "$PWD"'
    script = f"set -e\n{recipe.group(1)}{probe}\n"
    out = subprocess.run(["bash", "-c", script], cwd=repo, capture_output=True, text=True, check=True).stdout.split()
    assert len(out) == 1, "the plan file still shows in a diff against origin/main"
    assert Path(out[0]).resolve() != repo.resolve()
    assert _git(repo, "rev-parse", "main") != _git(repo, "rev-parse", "HEAD")
