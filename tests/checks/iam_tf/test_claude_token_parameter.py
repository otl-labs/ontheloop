"""The Claude Code token's SSM parameter: one literal-ARN reader, one script, one recorded home (rec-7648)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.checks import _common
from scripts.checks.iam_tf import validate_invoke_implies_resolve as vir
from scripts.checks.iam_tf import validate_secret_parameter_grants as grants
from scripts.session import protected_action_match as match

ROOT = Path(_common.ROOT)
SCRIPT = "scripts/ci/claude_token.sh"
PARAMETER = "/secret/agent-platform-claude-code-oauth-token"
LITERAL_SUFFIX = f":parameter{PARAMETER}"
ROOTS = ("terraform/personal", "terraform/bootstrap")
SMOKE = ".github/workflows/subagent-review-smoke.yml"
DETECTOR = "scripts/checks/ci_guards/_persona_llm_signatures.py"
DOCUMENT = re.compile(r'data\s+"aws_iam_policy_document"\s+"(\w+)"\s*\{')

BRANCH_READER = ("terraform/personal/oidc_ci_roles.tf", "github_ci_branch", "ClaudeTokenParameterRead", ["ssm:GetParameter"])
ADMIN_READER = ("terraform/bootstrap/platform_admin_policies.tf", "SecretParameterAdmin")


def _tf_texts() -> dict[str, str]:
    return {f"{rel}/{p.name}": p.read_text(encoding="utf-8") for rel in ROOTS for p in sorted((ROOT / rel).glob("*.tf"))}


def _literal_readers(texts: dict[str, str]) -> list[tuple]:
    found = []
    for name, text in texts.items():
        for stmt in grants.parse_statements(text):
            _, resources = stmt["resource"]
            if stmt["effect"] == "Allow" and any(r.endswith(LITERAL_SUFFIX) for r in resources or []):
                document = None
                for m in DOCUMENT.finditer(text):
                    block = vir._extract_block(text, m.end() - 1)
                    if any(s["sid"] == stmt["sid"] for s in grants.parse_statements(block)):
                        document = m.group(1)
                found.append((name, document, stmt["sid"], stmt["actions"]))
    return found


def _wild_secret(resource: str) -> bool:
    bare = re.sub(r"\$\{[^}]*\}", "", resource)
    return ":parameter/secret/" in bare and ("*" in bare or "?" in bare)


def _pattern_readers(texts: dict[str, str]) -> list[tuple]:
    return [
        (name, stmt["sid"])
        for name, text in texts.items()
        for stmt in grants.parse_statements(text)
        if stmt["effect"] == "Allow"
        and grants.covers_value_verb(stmt["actions"])
        and any(_wild_secret(r) for r in stmt["resource"][1] or [])
    ]


def test_ci_branch_role_is_the_one_personal_reader() -> None:
    texts = _tf_texts()
    assert _literal_readers(texts) == [BRANCH_READER]
    assert _pattern_readers(texts) == [ADMIN_READER]
    assert f'PARAMETER_NAME="{PARAMETER}"' in (ROOT / SCRIPT).read_text(encoding="utf-8")
    assert "claude_token" in match.COARSE
    shim = (ROOT / ".claude/hooks/protected_action_gate.sh").read_text(encoding="utf-8")
    words = re.search(r'^COARSE="([^"]*)"', shim, re.M)
    assert words and "claude_token" in words.group(1).split()

    extra = (
        'data "aws_iam_policy_document" "other" {\n  statement {\n    sid = "Other"\n    effect = "Allow"\n'
        f'    actions = ["ssm:GetParameter"]\n    resources = ["arn:aws:ssm:r:a{LITERAL_SUFFIX}"]\n  }}\n}}\n'
    )
    assert len(_literal_readers({**texts, "terraform/bootstrap/extra.tf": extra})) == 2
    wide = extra.replace(LITERAL_SUFFIX, ":parameter/secret/*")
    assert len(_pattern_readers({**texts, "terraform/bootstrap/extra.tf": wide})) == 2


def _smoke_problems(text: str) -> list[str]:
    job = yaml.safe_load(text)["jobs"]["smoke"]
    steps = job["steps"]
    run_at = next(i for i, s in enumerate(steps) if s.get("id") == "run-smoke")
    signed_in = [
        i
        for i, s in enumerate(steps)
        if str(s.get("uses", "")).startswith("aws-actions/configure-aws-credentials@")
        and s["with"]["role-to-assume"].endswith(":role/agent-platform-github-ci-branch")
        and s.get("if") == steps[run_at].get("if")
    ]
    problems = []
    if not signed_in or signed_in[0] > run_at:
        problems.append("no branch-role sign-in before the run step")
    if job.get("permissions", {}).get("id-token") != "write":
        problems.append("no id-token permission")
    if steps[run_at]["run"] != f"bash {SCRIPT} run -- bash scripts/ci/subagent_review_smoke.sh":
        problems.append("run step does not go through the script")
    if "CLAUDE_CODE_OAUTH_TOKEN" in text:
        problems.append("names the token variable or secret")
    return problems


def test_reviewer_smoke_gets_the_token_through_the_script() -> None:
    text = (ROOT / SMOKE).read_text(encoding="utf-8")
    assert _smoke_problems(text) == []
    old = text.replace(f"bash {SCRIPT} run -- ", "")
    assert _smoke_problems(old) == ["run step does not go through the script"]
    secret = text + "# ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}\n"
    assert _smoke_problems(secret) == ["names the token variable or secret"]
    other_role = text.replace("github-ci-branch", "github-ci-pr")
    assert _smoke_problems(other_role) == ["no branch-role sign-in before the run step"]


def _home_problems(doc: dict) -> list[str]:
    entry = doc["current_homes"]["ports.run_persona.claude_cli.credential"] or {}
    script = (ROOT / SCRIPT).read_text(encoding="utf-8")
    problems = []
    if entry.get("status") != "accepted":
        problems.append("not accepted")
    if f'PARAMETER_NAME="{entry.get("current_home")}"' not in script:
        problems.append("home is not the parameter the script reads")
    return problems


def test_registry_records_the_parameter_as_the_tokens_home() -> None:
    doc = yaml.safe_load((ROOT / "ontheloop/settings/current_homes.yaml").read_text(encoding="utf-8"))
    assert _home_problems(doc) == []
    key = "ports.run_persona.claude_cli.credential"
    assert _home_problems({"current_homes": {key: None}}) == ["not accepted", "home is not the parameter the script reads"]


def _other_namers(root: Path) -> list[str]:
    """Shell, Python and action files that name the script, beyond the script and the detector's pattern."""
    files = [
        p
        for base in ("scripts", "bin", ".claude/hooks", ".github/actions")
        for pattern in ("*.sh", "*.py", "action.yml")
        for p in (root / base).rglob(pattern)
    ]
    names = ("claude_token.sh", r"claude_token\.sh")
    return sorted(
        rel
        for p in files
        if (rel := p.relative_to(root).as_posix()) not in (SCRIPT, DETECTOR)
        and any(n in p.read_text(encoding="utf-8") for n in names)
    )


def test_only_workflow_steps_name_the_script(tmp_path: Path) -> None:
    assert _other_namers(ROOT) == []
    (tmp_path / "scripts" / "ci").mkdir(parents=True)
    (tmp_path / "scripts" / "ci" / "wrapper.sh").write_text(
        "exec bash scripts/ci/claude_token.sh run -- x\n", encoding="utf-8"
    )
    action = tmp_path / ".github" / "actions" / "x"
    action.mkdir(parents=True)
    (action / "action.yml").write_text("run: bash scripts/ci/claude_token.sh\n", encoding="utf-8")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "wrapper.sh").write_text("bash scripts/ci/claude_token.sh run -- x\n", encoding="utf-8")
    assert _other_namers(tmp_path) == [".github/actions/x/action.yml", "bin/wrapper.sh", "scripts/ci/wrapper.sh"]
