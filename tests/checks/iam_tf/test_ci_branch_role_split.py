"""The CI branch role is main's alone: a job on any other branch cannot assume it (rec-4480).

Every job that uses agent-platform-github-ci-branch runs from main, so its trust names refs/heads/main exactly, and no
role in either Terraform root trusts another branch.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.checks.iam_tf._ci_platform_role_iam import _jsonencode_statement_blocks
from tests.checks.iam_tf._platform_security_hcl import _block_body, _mask, _strip_comments

_TERRAFORM = Path(__file__).resolve().parents[3] / "terraform"
_ROLE_FILE = _TERRAFORM / "personal" / "oidc_ci_roles.tf"
_MAIN = "repo:${repo}:ref:refs/heads/main"
_AGENT = "repo:${repo}:ref:refs/heads/agent/*"
_SUB_RE = re.compile(
    r'"token\.actions\.githubusercontent\.com:sub"\s*=\s*flatten\(\[\s*'
    r"for repo in local\.github_repos : \[(?P<subs>[^\]]*)\]\s*\]\)"
)
_WEB_IDENTITY_RE = re.compile(r"WebIdentity|Federated|githubusercontent", re.I)
_INDIRECT_RE = re.compile(rf"{_WEB_IDENTITY_RE.pattern}|(?:source|override)_policy_documents", re.I)
_ALLOWED_SUBJECT = (
    r'"repo:\$\{repo\}:(?:ref:refs/heads/main|pull_request|ref:refs/pull/\*|environment:(?:[\w-]+|\$\{local\.\w+\}))"'
)
_ALLOWED_SUB_RE = re.compile(
    r'String(?:Equals|Like)\s*=\s*\{[^{}]*(?:\$\{[^{}]*\}[^{}]*)*"token\.actions\.githubusercontent\.com:sub"\s*=\s*'
    r"(?:flatten\(\s*)?\[\s*for repo in local\.github_repos\s*:\s*\[?\s*"
    rf"{_ALLOWED_SUBJECT}(?:\s*,\s*{_ALLOWED_SUBJECT})*\s*,?\s*\]?\s*\]\s*\)?\s*[\n}}]"
)
_ASSUME_ROLE_ONLY_RE = re.compile(r'\bAction\s*=\s*"sts:AssumeRole"')


def _is_literal_statement_list(trust: str) -> bool:
    """True when the trust is jsonencode of an object whose Statement list holds object literals and nothing else."""
    masked = _mask(trust)
    opening = re.match(r"assume_role_policy\s*=\s*jsonencode\(\s*\{", masked.lstrip())
    lists = list(re.finditer(r"\bStatement\s*=\s*\[", masked))
    if opening is None or len(lists) != 1:
        return False
    depth, outside = 0, []
    for index in range(lists[0].end(), len(masked)):
        char = masked[index]
        if char == "]" and depth == 0:
            rest = masked[index + 1 :]
            return not "".join(outside).strip(", \n\t") and re.match(r"\s*\}|[ \t]*\n\s*\w+\s*=", rest) is not None
        if depth == 0 and char != "{":
            outside.append(char)
        depth += {"{": 1, "[": 1, "}": -1, "]": -1}.get(char, 0)
    return False


def _has_literal_condition(statement: str) -> bool:
    """True when the statement's one Condition is an object literal with nothing wrapped around it."""
    masked = _mask(statement)
    found = list(re.finditer(r"\bCondition\s*=\s*", masked))
    if len(found) != 1 or masked[found[0].end() : found[0].end() + 1] != "{":
        return False
    body = _block_body(statement, found[0].end())
    rest = masked[found[0].end() + len(body) + 2 :]
    return re.match(r"\s*\}|[ \t]*[,\n]\s*\w+\s*=", rest) is not None


def trust_problems(text: str) -> list[str]:
    """Every way github_ci_branch's trust differs from: one statement whose StringLike sub list is the main ref."""
    role = re.search(r'^resource\s+"aws_iam_role"\s+"github_ci_branch"\s*\{', text, re.M)
    if role is None:
        return ["aws_iam_role.github_ci_branch not found"]
    statements = _jsonencode_statement_blocks(_block_body(text, role.end() - 1))
    if len(statements) != 1:
        return [f"expected one trust statement, found {len(statements)}"]
    stmt = _strip_comments(statements[0])
    condition = re.search(r"Condition\s*=\s*\{", _mask(stmt))
    if condition is None:
        return ["the trust has no Condition"]
    body = _block_body(stmt, condition.end() - 1)
    problems = []
    operators = {m.group(1): m.end() - 1 for m in re.finditer(r"^\s*(\w+)\s*=\s*\{", _mask(body), re.M)}
    if set(operators) != {"StringEquals", "StringLike"}:
        return [f"condition operators are {sorted(operators)}, expected StringEquals and StringLike"]
    subs = _SUB_RE.findall(_block_body(body, operators["StringLike"]))
    if len(subs) != 1 or body.count(":sub") != 1:
        problems.append("the sub condition is not one StringLike list over local.github_repos")
    elif [s.strip() for s in subs[0].split(",") if s.strip()] != [f'"{_MAIN}"']:
        problems.append(f"the trust names a subject other than main: {' '.join(subs[0].split())}")
    return problems


def github_trust_problems(files: dict[str, str]) -> list[str]:
    """Every role of one root whose GitHub trust is not a plain list of allowed subjects; a form it cannot read is reported."""
    documents = {
        m.group(1): _block_body(text, m.end() - 1)
        for text in files.values()
        for m in re.finditer(r'^data\s+"aws_iam_policy_document"\s+"([\w-]+)"\s*\{', text, re.M)
    }
    problems = []
    for text in files.values():
        for role in re.finditer(r'^resource\s+"aws_iam_role"\s+"([\w-]+)"\s*\{', text, re.M):
            body = _strip_comments(_block_body(text, role.end() - 1))
            source = re.search(
                r"^\s*assume_role_policy\s*=\s*(jsonencode\(|data\.aws_iam_policy_document\.([\w-]+)\.json\s*$)", body, re.M
            )
            if source is None:
                problems.append(f"{role.group(1)}: the trust is neither jsonencode nor a policy document of this root")
            elif source.group(2):
                if _INDIRECT_RE.search(_strip_comments(documents.get(source.group(2), "Federated"))):
                    problems.append(f"{role.group(1)}: a GitHub trust is written inline, never in a policy document")
            else:
                trust = body[source.start() :]
                if not _is_literal_statement_list(trust):
                    problems.append(f"{role.group(1)}: the trust is not a literal list of statements")
                for stmt in _jsonencode_statement_blocks(trust):
                    plain = _ASSUME_ROLE_ONLY_RE.search(stmt) and not _WEB_IDENTITY_RE.search(stmt)
                    if not plain and (
                        stmt.count(":sub") != 1 or not _ALLOWED_SUB_RE.search(stmt) or not _has_literal_condition(stmt)
                    ):
                        problems.append(f"{role.group(1)}: the sub condition is not a list of allowed subjects")
    return problems


def _root(name: str) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted((_TERRAFORM / name).glob("*.tf"))}


def test_agent_refs_cannot_assume_the_main_only_role() -> None:
    assert trust_problems(_ROLE_FILE.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("root", ["personal", "bootstrap"])
def test_no_role_in_either_root_trusts_another_branch(root: str) -> None:
    files = _root(root)
    assert sum(len(_WEB_IDENTITY_RE.findall(_strip_comments(text))) for text in files.values())
    assert github_trust_problems(files) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (f'"{_MAIN}"', f'"{_MAIN}",\n "{_AGENT}"'),
        (f'"{_MAIN}"', f'"{_AGENT}"'),
        (f'"{_MAIN}"', '"repo:${repo}:*"'),
        (f'"{_MAIN}"', f'"{_MAIN}", local.more'),
        ("StringLike = {", "StringNotLike = {"),
        ("StringLike = {", "StringLikeIfExists = {"),
        (":sub", ":repository"),
        ('resource "aws_iam_role" "github_ci_branch"', 'resource "aws_iam_role" "renamed"'),
    ],
)
def test_a_wider_or_unreadable_trust_is_reported(old: str, new: str) -> None:
    text = _ROLE_FILE.read_text(encoding="utf-8")
    assert old in text
    assert trust_problems(text.replace(old, new, 1))


_BARE_TRUST = """
resource "aws_iam_role" "r" {
  assume_role_policy = jsonencode({
    Statement = [{
      Action = "sts:AssumeRoleWithWebIdentity"
    }]
  })
}
"""
_DOCUMENT_TRUST = """
data "aws_iam_policy_document" "t" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
  }
}
resource "aws_iam_role" "r" {
  assume_role_policy = data.aws_iam_policy_document.t.json
}
"""


@pytest.mark.parametrize(
    "subject",
    [
        '"repo:${repo}:ref:refs/heads/agent/*"',
        '"repo:${repo}:ref:refs/heads/*"',
        '"repo:${repo}:ref:refs/heads/main*"',
        '"repo:${repo}:ref:refs/*"',
        '"repo:${repo}:*"',
        '"repo:*"',
        '"repo:${repo}:environment:*"',
        "local.subject",
        '"repo:${repo}:ref:refs/heads/main", local.more',
    ],
)
def test_a_wider_subject_on_any_role_is_reported(subject: str) -> None:
    files = _root("personal")
    name = "oidc_pipeline_roles.tf"
    assert f'"{_MAIN}"' in files[name]
    files[name] = files[name].replace(f'"{_MAIN}"', subject, 1)
    assert github_trust_problems(files)


@pytest.mark.parametrize(
    "text",
    [
        _DOCUMENT_TRUST,
        'resource "aws_iam_role" "r" {\n  assume_role_policy = local.trust\n}\n',
        'resource "aws_iam_role" "r" {\n  assume_role_policy = data.aws_iam_policy_document.gone.json\n}\n',
        _BARE_TRUST,
    ],
)
def test_an_unreadable_or_unconditioned_trust_is_reported(text: str) -> None:
    assert github_trust_problems({"x.tf": text})


@pytest.mark.parametrize(
    "statements",
    [
        '[{ Action = "sts:AssumeRole" }, local.wide]',
        'concat([{ Action = "sts:AssumeRole" }], local.wide)',
        '[{ Action = "sts:AssumeRole" }] == [] ? [] : local.wide',
        "[for s in local.wide : s]",
        '[{ Action = "sts:*", Principal = local.p }]',
        '[{ NotAction = "sts:AssumeRole", Principal = local.p }]',
    ],
)
def test_a_trust_statement_the_check_cannot_read_is_reported(statements: str) -> None:
    role = 'resource "aws_iam_role" "r" {\n  assume_role_policy = jsonencode({\n    Statement = %s\n  })\n}\n'
    assert github_trust_problems({"x.tf": role % '[{ Action = "sts:AssumeRole" }]'}) == []
    assert github_trust_problems({"x.tf": role % statements})


@pytest.mark.parametrize("wrapper", ["merge(%s, local.wide)", "var.wide ? local.wide : %s", "var.wide ? %s : local.wide"])
def test_a_wrapped_condition_is_reported(wrapper: str) -> None:
    role = (
        'resource "aws_iam_role" "r" {\n  assume_role_policy = jsonencode({\n    Statement = [{\n'
        '      Action    = "sts:AssumeRoleWithWebIdentity"\n      Condition = %s\n    }]\n  })\n}\n'
    )
    literal = (
        '{ StringLike = { "token.actions.githubusercontent.com:sub" = [for repo in local.github_repos : "%s"] } }' % _MAIN
    )
    assert github_trust_problems({"x.tf": role % literal}) == []
    assert github_trust_problems({"x.tf": role % (wrapper % literal)})


def test_a_role_with_a_hyphenated_label_is_read() -> None:
    files = {"x.tf": _BARE_TRUST.replace('"aws_iam_role" "r"', '"aws_iam_role" "r-x"')}
    assert any(problem.startswith("r-x:") for problem in github_trust_problems(files))
