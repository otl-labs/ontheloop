"""rec-6090: two permissions boundaries, one for the CI apply role and one for every other bounded role.

Text tests over terraform/bootstrap and terraform/personal. The apply role alone carries the ceiling that writes IAM; the
shared ceiling holds IAM reads only. A fence both documents hold is the same statement in both, and neither boundary
allows an action the boundary it replaces did not.
"""

from __future__ import annotations

import fnmatch
import re

import pytest

from scripts.checks.iam_tf import validate_telemetry_writer_principals as principals
from scripts.contracts import load_contract
from tests.checks.iam_tf._boundary_documents import _ROOT, _env, _local_json, _minified, _statements

pytestmark = pytest.mark.unit

_SHARED = "agent-platform-github-ci-apply-boundary"
_OWN = "agent-platform-github-ci-apply-role-boundary"
_APPLY = "agent-platform-github-ci-apply"
_FILES = {_SHARED: "github_ci_apply_boundary", _OWN: "github_ci_apply_role_boundary"}
_OWN_PROD_BYTES = 5508
_LIMIT = 6144
_IAM_FENCES = {
    "DenyIAMEscalation",
    "DenyBoundaryRemoval",
    "DenyBoundaryPolicyModification",
    "DenyBoundedWriteOnProtectedRoles",
    "DenyWriteOnWatchedRoles",
}
_NOT_FOR_THE_APPLY_ROLE = {"DenyCiAgentRoleStatePlanAndTranscriptIO"}
_IAM_READS = ("iam:get", "iam:list")


def _docs(sit: bool = False) -> dict[str, dict]:
    boot = _ROOT / "terraform" / "bootstrap"
    return {
        name: _local_json((boot / f"{stem}.tf").read_text(encoding="utf-8"), f"{stem}_policy_json", _env(sit))
        for name, stem in _FILES.items()
    }


def _roles() -> dict[str, str]:
    """Every aws_iam_role that names a boundary, by role name (or address when the name is computed)."""
    out: dict[str, str] = {}
    for root in ("personal", "bootstrap"):
        for path in sorted((_ROOT / "terraform" / root).glob("*.tf")):
            text = re.sub(r"(?m)^\s*#.*$", "", path.read_text(encoding="utf-8"))
            for res, body in re.findall(r'resource\s+"aws_iam_role"\s+"(\w+)"\s*\{(.*?)\n\}', text, re.S):
                bound = re.search(r"^\s*permissions_boundary\s*=\s*(.+)$", body, re.M)
                name = re.search(r'^\s*name\s*=\s*"([^"$]+)"', body, re.M)
                if bound:
                    out[name.group(1) if name else f"{path.name}:{res}"] = bound.group(1).strip()
    return out


def _boundary_of(expr: str) -> str:
    if expr.startswith('"'):
        return expr.strip('"').rsplit(":policy/", 1)[-1]
    match = re.fullmatch(r"aws_iam_policy\.(\w+)\.arn", expr)
    return {stem: name for name, stem in _FILES.items()}.get(match.group(1) if match else "", expr)


def family_problems(roles: dict[str, str]) -> list[str]:
    out = [] if _APPLY in roles else ["the apply role carries no boundary"]
    for role, expr in roles.items():
        want = _OWN if role == _APPLY else _SHARED
        if _boundary_of(expr) != want:
            out.append(f"{role} carries {_boundary_of(expr)}, not {want}")
    return out


def fence_problems(docs: dict[str, dict]) -> list[str]:
    shared, own = _statements(docs[_SHARED]), _statements(docs[_OWN])
    out = [
        f"{name} has a statement with no Sid of its own, which the comparison below would not see"
        for name, parsed in ((_SHARED, shared), (_OWN, own))
        if len(parsed) != len(docs[name]["Statement"])
    ]
    if set(own) - set(shared) != _IAM_FENCES:
        out.append(f"only the IAM fences may be the apply role's alone: {sorted(set(own) - set(shared))}")
    if set(shared) - set(own) != _NOT_FOR_THE_APPLY_ROLE:
        out.append(f"the apply role's boundary lacks {sorted(set(shared) - set(own))}")
    both = (set(shared) & set(own)) - {"DataPlaneAllow"}
    return out + [f"{sid} differs between the two boundaries" for sid in sorted(both) if shared[sid] != own[sid]]


def ceiling_problems(docs: dict[str, dict]) -> list[str]:
    allows = {n: [s for s in d["Statement"] if s["Effect"] == "Allow"] for n, d in docs.items()}
    out = [f"{n} has Allows {[s['Sid'] for s in a]}" for n, a in allows.items() if [s["Sid"] for s in a] != ["DataPlaneAllow"]]
    shared, own = (set(allows[n][0]["Action"]) for n in (_SHARED, _OWN))
    if shared - own:
        out.append(f"the shared ceiling allows what the apply role's does not: {sorted(shared - own)}")
    # The service part may itself be a wildcard ("i*:PassRole", "*:*"), so it is matched as a pattern against "iam".
    writes = [
        a for a in shared if fnmatch.fnmatchcase("iam", a.lower().split(":")[0]) and not a.lower().startswith(_IAM_READS)
    ]
    return out + [f"the shared ceiling allows an IAM write: {a}" for a in sorted(writes)]


def test_every_bounded_role_names_its_family_boundary() -> None:
    roles = _roles()
    assert len(roles) >= 22, sorted(roles)
    assert family_problems(roles) == []


def test_the_shared_fences_are_the_same_in_both_boundaries() -> None:
    assert fence_problems(_docs()) == []


def test_the_apply_role_cannot_write_the_content_reader() -> None:
    deny = _statements(_docs()[_OWN])["DenyBoundedWriteOnProtectedRoles"]
    reader = f"arn:aws:iam::{_env()['var.account_id']}:role/telemetry-content-reader"
    assert deny["Effect"] == "Deny" and not any(fnmatch.fnmatchcase(reader, p) for p in deny["NotResource"])


def test_only_the_apply_role_boundary_allows_an_iam_write() -> None:
    assert ceiling_problems(_docs()) == []


def test_the_apply_role_boundary_renders_its_pinned_size() -> None:
    assert _minified(_docs()[_OWN]) == _OWN_PROD_BYTES
    assert _OWN_PROD_BYTES < _minified(_docs(sit=True)[_OWN]) < _LIMIT


def test_a_swapped_or_missing_boundary_is_red() -> None:
    roles = _roles()
    assert family_problems({**roles, _APPLY: "aws_iam_policy.github_ci_apply_boundary.arn"})
    assert family_problems({**roles, "agent-platform-github-ci-branch": f'"arn:aws:iam::x:policy/{_OWN}"'})
    assert family_problems({k: v for k, v in roles.items() if k != _APPLY})


@pytest.mark.parametrize("sid", ["DenyVerdictAppKeyRead", "DenyBoundaryRemoval", "DenyTelemetryBlobPut"])
def test_a_dropped_or_changed_fence_is_red(sid: str) -> None:
    docs = _docs()
    dropped = {**docs, _OWN: {"Statement": [s for s in docs[_OWN]["Statement"] if s["Sid"] != sid]}}
    assert fence_problems(dropped)
    if sid not in _IAM_FENCES:
        changed = [{**s, "Resource": "x"} if s["Sid"] == sid else s for s in docs[_OWN]["Statement"]]
        assert fence_problems({**docs, _OWN: {"Statement": changed}})


@pytest.mark.parametrize("action", ["iam:PassRole", "iam:*", "*", "iam:CreateRole", "i*:PassRole", "*:PassRole"])
def test_an_iam_write_in_the_shared_ceiling_is_red(action: str) -> None:
    docs = _docs()
    first, *rest = docs[_SHARED]["Statement"]
    widened = {"Statement": [{**first, "Action": [*first["Action"], action]}, *rest]}
    assert ceiling_problems({**docs, _SHARED: widened})
    both = {
        name: {"Statement": [{**d["Statement"][0], "Action": [*d["Statement"][0]["Action"], action]}, *d["Statement"][1:]]}
        for name, d in docs.items()
    }
    assert any("IAM write" in p for p in ceiling_problems(both))


@pytest.mark.parametrize("sid", [None, "DenyTelemetryBlobPut"])
def test_a_statement_hidden_from_the_comparison_is_red(sid: str | None) -> None:
    docs = _docs()
    extra = {"Effect": "Deny", "Action": ["s3:*"], "Resource": "*", **({"Sid": sid} if sid else {})}
    assert fence_problems({**docs, _OWN: {"Statement": [extra, *docs[_OWN]["Statement"]]}})


@pytest.mark.parametrize("policy", ["aws_iam_policy.{stem}.arn", '"arn:aws:iam::${{var.account_id}}:policy/{name}"'])
@pytest.mark.parametrize("name", [_SHARED, _OWN])
def test_a_boundary_attached_as_a_grant_is_red(name: str, policy: str) -> None:
    classes = list(load_contract(_ROOT / principals.CONTRACT_REL).contract.governance.principal_classes)
    registry, problems = principals.load_registry((_ROOT / principals.REGISTRY_REL).read_text(encoding="utf-8"), classes)
    assert registry is not None and not problems, problems
    tree = {
        p.relative_to(_ROOT).as_posix(): p.read_text(encoding="utf-8")
        for rel in principals._ROOTS
        for p in sorted((_ROOT / rel).glob("*.tf"))
    }
    assert principals.analyse(tree, registry)[0] == []
    tree["terraform/bootstrap/zz.tf"] = (
        'resource "aws_iam_role_policy_attachment" "zz" {\n  role       = aws_iam_role.other.name\n'
        f"  policy_arn = {policy.format(stem=_FILES[name], name=name)}\n}}\n"
    )
    findings = principals.analyse(tree, registry)[0]
    assert any("permissions boundary" in f for f in findings), findings
