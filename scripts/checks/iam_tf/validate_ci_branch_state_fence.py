"""CI branch-role state fence (rec-4632, slice S1 of the trusted plan executor) and S3 write list (rec-6663).

agent-platform-github-ci-branch is trusted from refs/heads/agent/*, so unreviewed pushes run under it. Its policy
document (source_policy_documents resolved transitively) must keep at least one unconditioned Deny of the five S3
object verbs on tfstate/*, tfplan/* and ci-rca-evidence/review-transcripts/*. An unresolvable document fails loud
(Decision 129 clause 4). Credential-free text parsing; the live-IAM proof is the post-deploy simulate in the plan.

The role may change S3 objects only by PutObject on WRITE_PATTERNS, the object names its jobs write; any other grant
that is not a read is a finding, whatever prefix it names, and so is a second grant path on the role or a list or
document this text parser cannot read whole.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase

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
    problems += _grant_path_problems(text)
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
