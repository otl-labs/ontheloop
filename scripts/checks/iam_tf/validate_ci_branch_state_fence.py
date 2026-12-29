"""CI branch-role state fence (rec-4632, slice S1 of the trusted plan executor) and S3 write list (rec-6663).

agent-platform-github-ci-branch is trusted from main only (rec-4480); this fence holds whatever its trust says. Its policy
document (source_policy_documents resolved transitively) must keep at least one unconditioned Deny of the five S3
object verbs on tfstate/*, tfplan/* and ci-rca-evidence/review-transcripts/*. An unresolvable document fails loud
(Decision 129 clause 4). Credential-free text parsing; the live-IAM proof is the post-deploy simulate in the plan.

The role may change S3 objects only by PutObject on WRITE_PATTERNS, the object names its jobs write; any other grant
that is not a read is a finding, whatever prefix it names, and so is a second grant path on the role or a list or
document this text parser cannot read whole. Every S3 resource policy in the root holds literal Deny statements only,
and every resource and data block opens on one line with two quoted word labels, the form these text checks read.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from typing import cast

from scripts.checks import _common, registry
from scripts.checks.iam_tf import validate_convergence_writer_isolation as _cwi
from scripts.checks.iam_tf import validate_invoke_implies_resolve as _vir
from scripts.checks.iam_tf import validate_planner_secret_value_reads as _planner

FENCE_SID = "DenyStatePlanAndReviewTranscriptIO"
FENCE_ACTIONS = frozenset({"s3:GetObject", "s3:GetObjectVersion", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"})
FENCE_PREFIXES = ("tfstate/*", "tfplan/*", "ci-rca-evidence/review-transcripts/*")
WRITE_PATTERNS = ("ci-rca-evidence/*.json", "cost-reconciliation-reports/*.md")
_READ_ACTIONS = frozenset({"s3:getobject", "s3:listbucket", "s3:getbucketlocation"})
_BUCKET_REF = "${aws_s3_bucket.data_lake.arn}"
_ROLE = "github_ci_branch"
_COMMENT_LINE_RE = re.compile(r"^[ \t]*(?:#|//).*$", re.MULTILINE)
_UNPARSED_RE = re.compile(r'\b(?:not_resources|not_actions|override_policy_documents)\b|\bdynamic\s+"')
_COMPUTED_ACTIONS_RE = re.compile(r'\bactions\s*=(?!\s*\[\s*(?:"[^"$]*"\s*,?\s*)*\])')
_POLICY_RESOURCE_RE = re.compile(r'resource\s+"aws_iam_(?:role_polic\w+|policy_attachment)"\s+"\w+"\s*\{')
_BLOCK_LINE_RE = re.compile(r"^[ \t]*(?:resource|data)\b(?![ \t]*[=.])[^\n]*", re.MULTILINE)
_READABLE_BLOCK_LINE_RE = re.compile(r'[ \t]*(?:resource|data)[ \t]+"\w+"[ \t]+"\w+"[ \t]*\{.*')
_TOKEN_RE = re.compile(
    r"(?P<space>[ \t\r]+|(?:#|//)[^\n]*)|(?P<block>/\*(?:.*?\*/)?)"
    r"|(?P<heredoc><<-?(?P<tag>\w+)[ \t\r]*\n.*?^[ \t]*(?P=tag)[ \t\r]*$)"
    r"|(?P<word>[\w-]+)|(?P<mark>==|=>|!=|<=|>=|<<|.|\n)",
    re.DOTALL | re.MULTILINE,
)
_STRING_PART_RE = re.compile(r'\\.|\$\$\{|%%\{|[$%]\{|/[/*]|#|["{}\n]')
_OPEN, _CLOSE = ("{", "[", "("), ("}", "]", ")")
_ROLE_REF_RE = re.compile(rf"\baws_iam_role\.{_ROLE}\.|agent-platform-github-ci-branch\"")

_ROLE_BLOCK_RE = re.compile(rf'resource\s+"aws_iam_role"\s+"{_ROLE}"\s*\{{')
_ROLE_ATTR_RE = re.compile(r"^[ \t]*(roles?)[ \t]*=[ \t]*(\[[^\]]*\]|[^\n]*)", re.MULTILINE)
_DIRECT_ROLE = r'(?:aws_iam_role\.\w+\.(?:id|name)|"[^"$]*")'
_DIRECT_ROLE_RE = re.compile(rf"\s*(?:{_DIRECT_ROLE}|\[\s*(?:{_DIRECT_ROLE}\s*,?\s*)+\])\s*")


def _is_fence(stmt: dict) -> bool:
    if stmt["effect"] != "Deny" or stmt["conditions"]:
        return False
    actions = set(stmt["actions"])
    if "s3:*" not in actions and not FENCE_ACTIONS <= actions:
        return False
    resources = set(_vir._QUOTED_RE.findall(stmt["resources_raw"]))
    return all(f"{_BUCKET_REF}/{p}" in resources for p in FENCE_PREFIXES)


def fence_problems(text: str) -> list[str]:
    text = _COMMENT_LINE_RE.sub("", text)
    docs = _cwi._parse_full_policy_documents(text)
    role_policy = _vir._parse_role_policy_map(text)
    doc_name = role_policy.get(_ROLE)
    if not doc_name:
        return [f"cannot resolve {_ROLE}'s policy document from the HCL"]
    block = next((m for m in _vir._DATA_BLOCK_RE.finditer(text) if m.group("name") == doc_name), None)
    if block and _UNPARSED_RE.search(_vir._extract_block(text, block.end() - 1)):
        return [
            f"{doc_name} uses not_resources, not_actions, override_policy_documents or dynamic blocks the check cannot parse"
        ]
    unresolved: list[str] = []
    statements = _vir._resolve_statements(doc_name, docs, unresolved=unresolved)
    if unresolved:
        return [f"{_ROLE} references unresolvable policy document(s) {sorted(set(unresolved))!r}"]
    if not any(_is_fence(s) for s in statements):
        return [
            (
                f"{_ROLE} has no unconditioned Deny of {sorted(FENCE_ACTIONS)} on {list(FENCE_PREFIXES)} "
                f"(expected statement {FENCE_SID})"
            )
        ]
    return []


def _is_s3(action: str) -> bool:
    return fnmatchcase("s3", action.partition(":")[0].lower())


def _document_bodies(text: str, doc_name: str, docs: dict[str, dict]) -> list[str]:
    names, queue = set(), [doc_name]
    while queue:
        name = queue.pop()
        if name not in names:
            names.add(name)
            queue += docs.get(name, {"sources": []})["sources"]
    return [_vir._extract_block(text, m.end() - 1) for m in _vir._DATA_BLOCK_RE.finditer(text) if m.group("name") in names]


def _grant_path_problems(text: str) -> list[str]:
    bodies = [_vir._extract_block(text, m.end() - 1) for m in _POLICY_RESOURCE_RE.finditer(text)]
    problems = []
    policies = sum(bool(_ROLE_REF_RE.search(b)) for b in bodies)
    if policies != 1:
        problems.append(f"{_ROLE} has {policies} policy resources; the check reads exactly one")
    for body in bodies:
        attrs = _ROLE_ATTR_RE.findall(body)
        if not attrs or not all(_DIRECT_ROLE_RE.fullmatch(value) for _, value in attrs):
            problems.append("a role policy resource names its role indirectly, so it may be a second policy on " + _ROLE)
    role = _ROLE_BLOCK_RE.search(text)
    if role and _planner._ROLE_INLINE_RE.search(_vir._extract_block(text, role.end() - 1)):
        problems.append(f"aws_iam_role.{_ROLE} sets inline_policy or managed_policy_arns, a grant the check cannot see")
    return problems


def _string_end(text: str, start: int) -> int | None:
    """Index after the quoted string opening at start, interpolations included; None when it cannot be read."""
    stack = ['"']
    for match in _STRING_PART_RE.finditer(text, start + 1):
        part = match[0]
        if stack[-1] == '"':
            if part == "\n":
                return None
            if part == '"':
                stack.pop()
            elif part in ("${", "%{"):
                stack.append("{")
        elif part in ("#", "//", "/*"):
            return None
        elif part in ('"', "{"):
            stack.append(part)
        elif part == "}":
            stack.pop()
        if not stack:
            return match.end()
    return None


def _tokens(text: str) -> list[str] | None:
    """The words, marks and whole strings of text, without comments; None when a string or comment cannot be read."""
    tokens, at = [], 0
    while at < len(text):
        if text[at] == '"':
            end = _string_end(text, at)
            if end is None:
                return None
            tokens.append(text[at:end])
        else:
            match = cast(re.Match[str], _TOKEN_RE.match(text, at))  # the last alternative takes any character
            end = match.end()
            if match.lastgroup == "block" or match[0] == "<<":
                return None
            if match.lastgroup != "space":
                tokens.append(match[0])
        at = end
    return tokens


def _value_end(tokens: list[str], at: int) -> int:
    """Index of the ',', newline or closing bracket that ends the expression starting at tokens[at]."""
    depth = 0
    while at < len(tokens) and (depth or tokens[at] not in (",", "\n", *_CLOSE)):
        depth += (tokens[at] in _OPEN) - (tokens[at] in _CLOSE)
        at += 1
    return at


def _skip(tokens: list[str], at: int) -> int:
    while at < len(tokens) and tokens[at] in (",", "\n"):
        at += 1
    return at


def _object(tokens: list[str], at: int) -> tuple[list[tuple[str, int, int]], int] | None:
    """The (key, value start, value end) entries of the object at tokens[at] and its end; None unless keys are literal."""
    if tokens[at : at + 1] != ["{"]:
        return None
    entries, at = [], _skip(tokens, at + 1)
    while tokens[at : at + 1] != ["}"]:
        key, sign = tokens[at : at + 2] if len(tokens) > at + 1 else ("", "")
        if not re.fullmatch(r'[\w-]+|"(?!(?:Effect|Statement)")[^"\\$%]*"', key) or sign not in ("=", ":"):
            return None
        end = _value_end(tokens, at + 2)
        entries.append((key, at + 2, end))
        at = _skip(tokens, end)
    return entries, at + 1


def _is_deny_only(tokens: list[str], at: int) -> bool:
    """True when the value at tokens[at] is a jsonencode object whose one Statement list holds only literal Deny objects."""
    if tokens[at : at + 2] != ["jsonencode", "("]:
        return False
    document = _object(tokens, at + 2)
    if not document or tokens[document[1] : document[1] + 1] != [")"]:
        return False
    if tokens[document[1] + 1 : document[1] + 2] not in ([], ["\n"], ["}"]):
        return False
    lists = [(start, end) for key, start, end in document[0] if key == "Statement"]
    if len(lists) != 1 or tokens[lists[0][0]] != "[":
        return False
    at, statements = _skip(tokens, lists[0][0] + 1), 0
    while tokens[at : at + 1] != ["]"]:
        statement = _object(tokens, at)
        if not statement or tokens[statement[1] : statement[1] + 1] not in ([","], ["\n"], ["]"]):
            return False
        if [tokens[start:end] for key, start, end in statement[0] if key == "Effect"] != [['"Deny"']]:
            return False
        at, statements = _skip(tokens, statement[1]), statements + 1
    return statements > 0 and at + 1 == lists[0][1]


def _s3_policy_problems(tokens: list[str]) -> list[str]:
    problems = []
    for at, token in enumerate(tokens):
        if token != "resource" or not tokens[at + 1 : at + 2] or not tokens[at + 1].startswith('"aws_s3'):
            continue
        end = _value_end(tokens, at + 3)
        for i in range(at + 4, end):
            if (
                tokens[i].strip('"') in ("policy", "resource_policy")
                and tokens[i + 1] == "="
                and not _is_deny_only(tokens, i + 2)
            ):
                name = ".".join(t.strip('"') for t in tokens[at + 1 : at + 3])
                problems.append(f"{name} has a policy that is not a jsonencode list of literal Deny statements")
    return problems


def _root_problems(text: str) -> list[str]:
    problems = [
        f"block line {line.strip()!r} is not one line with two quoted word labels, so the check cannot read it"
        for line in _BLOCK_LINE_RE.findall(text)
        if not _READABLE_BLOCK_LINE_RE.fullmatch(line)
    ]
    tokens = _tokens(text)
    if tokens is None:
        return problems + [
            "terraform/personal holds a block comment or an unclosed string or heredoc, so the check cannot read it"
        ]
    return problems + _s3_policy_problems(tokens)


def write_problems(text: str) -> list[str]:
    """Every way the role could change an S3 object other than PutObject on WRITE_PATTERNS."""
    text = _COMMENT_LINE_RE.sub("", text)
    docs = _cwi._parse_full_policy_documents(text)
    doc_name = _vir._parse_role_policy_map(text).get(_ROLE)
    if not doc_name:
        return [f"cannot resolve {_ROLE}'s policy document from the HCL"]
    unresolved: list[str] = []
    statements = _vir._resolve_statements(doc_name, docs, unresolved=unresolved)
    if unresolved:
        return [f"{_ROLE} references unresolvable policy document(s) {sorted(set(unresolved))!r}"]
    problems = []
    if any(_UNPARSED_RE.search(b) or _COMPUTED_ACTIONS_RE.search(b) for b in _document_bodies(text, doc_name, docs)) or (
        _planner._unparsed_documents(doc_name, _planner._parse_documents(text))
    ):
        problems.append(f"{_ROLE}'s policy documents hold a construct, source or actions list the check cannot parse")
    problems += _grant_path_problems(text) + _root_problems(text)
    allowed = {f"{_BUCKET_REF}/{p}" for p in WRITE_PATTERNS}
    for stmt in statements:
        if stmt["effect"] != "Allow":
            continue
        for action in stmt["actions"]:
            if not _is_s3(action) or action.lower() in _READ_ACTIONS:
                continue
            resources = _vir._QUOTED_RE.findall(stmt["resources_raw"])
            computed = _vir._QUOTED_RE.sub("", stmt["resources_raw"]).replace(",", "").strip()
            if action != "s3:PutObject" or computed or not resources or not set(resources) <= allowed:
                problems.append(f"{_ROLE} statement {stmt['sid']} allows {action} beyond {list(WRITE_PATTERNS)}")
    return problems


@registry.register("validate_ci_branch_state_fence", owner="platform")
def validate_ci_branch_state_fence(failed: list[str]) -> None:
    """Fail unless github_ci_branch keeps the state Deny (rec-4632) and writes only its own S3 objects (rec-6663)."""
    print("\n=== CI branch-role state fence and S3 write list (rec-4632, rec-6663) ===")
    personal_dir = _common.ROOT / _vir._PERSONAL_DIR_REL
    text = _vir._read_root_text(personal_dir)
    if not text:
        registry.skipped(f"no *.tf file readable under {personal_dir}")
        failed.append(f"ci-branch-state-fence: cannot read any *.tf file under {personal_dir}")
        print(f"  FAIL: cannot read any *.tf file under {personal_dir}")
        return
    registry.examined(len(list(personal_dir.glob("*.tf"))), unit="personal_tf_files")
    problems = fence_problems(text) + write_problems(text)
    for problem in problems:
        failed.append(f"ci-branch-state-fence: {problem}")
        print(f"  FAIL: {problem}")
    if not problems:
        print(f"  PASS: {_ROLE} carries {FENCE_SID} and writes only {', '.join(WRITE_PATTERNS)}.")


if __name__ == "__main__":  # pragma: no cover
    _failed: list[str] = []
    validate_ci_branch_state_fence(_failed)
    for _f in _failed:
        print(f"  - {_f}")
    raise SystemExit(1 if _failed else 0)
