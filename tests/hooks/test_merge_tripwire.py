"""merge_tripwire.sh: a finite marker list over Bash and Monitor payload text (rec-6287)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "merge_tripwire.sh"
MARKER = "HOOK-BLOCK v1 hook=merge_tripwire (rule HB-1)"
_BS = "\\"

REFUSED = [
    "gh pr merge 3",
    "GH PR MERGE 3",
    "gh pr  merge 3",
    "(gh pr merge 3)",
    "ls;gh pr merge 3",
    "$(gh pr merge 3)",
    "`gh pr merge 3`",
    "true&&gh pr merge 3",
    "ls\ngh pr merge 3",
    "gh pr merge 3\n",
    "gh\tpr\tmerge 3",
    "env GH_TOKEN=x gh pr merge 3",
    f"gh pr mer{_BS}ge 3",
    f"gh pr {_BS}\nmerge 3",
    "gh pr -R o/r merge 3 --squash",
    "/usr/bin/gh pr merge 3",
    "gh pr mer''ge 3",
    f"gh pr mer{_BS}\nge 3",
    "gh api -X PUT repos/o/r/pulls/3/merge -f sha=X",
    "gh api -X PUT repos/{owner}/{repo}/pulls/3/ccr/auto_merge",
    "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
    "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {}) { clientMutationId } }'",
    "curl -X PUT https://api.github.com/repos/o/r/pulls/3/merge",
]

PASSED = [
    "bin/venv-python -m scripts.session.merge_pr --pr 3 --sha " + "a" * 40,
    "git merge origin/main",
    "git merge-base a b",
    "gh pr view 3 --json mergeable",
    "gh api repos/o/r/pulls/3 --jq .mergeable",
    "gh pr view 3; git merge main",
    "gh pr view 3 && git merge main",
    "gh pr checks 3 | grep merge",
    "echo high pr merge",
    "ls",
]


def _payloads(command: str, tool: str = "Bash") -> list[str]:
    body = {"tool_name": tool, "tool_input": {"command": command}}
    return [json.dumps(body), json.dumps(body, separators=(",", ":"))]


def _run(payload: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True, text=True, timeout=30, check=False)


def test_plain_merge_commands_refused() -> None:
    cases = [(c, "Bash") for c in REFUSED] + [("gh pr merge 3", "Monitor")]
    for command, tool in cases:
        for payload in _payloads(command, tool):
            done = _run(payload)
            assert done.returncode == 2, (command, payload)
            assert done.stderr.rstrip("\n").endswith(MARKER) and "scripts.session.merge_pr" in done.stderr, command


def test_other_commands_pass() -> None:
    for command in PASSED:
        for payload in _payloads(command):
            done = _run(payload)
            assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), (command, payload)
    done = _run(json.dumps({"tool_input": {"command": "ls"}}))
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_registered_in_bash_monitor_group() -> None:
    for path in (".claude/settings.json", ".claude/hooks/hooks.json"):
        data = json.loads((ROOT / path).read_text(encoding="utf-8"))
        group = next(g for g in data["hooks"]["PreToolUse"] if g["matcher"] == "^(Bash|Monitor)$")
        assert any("merge_tripwire.sh" in h["command"] for h in group["hooks"]), path
