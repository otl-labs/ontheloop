"""Keeps terraform/personal and terraform/github on main inside the trusted plan's own HCL screen.

PLAN-trusted-plan-cutover (rec-4637) and PLAN-trusted-plan-github-root (rec-4638).

The trusted plan job refuses any PR whose Terraform fails scripts/ci/terraform_hcl_screen.py. If main itself
failed it, every later PR's plan would be refused. HCL that needs a new resource type, data type, function, file()
path, input variable or attribute read needs its row in terraform_hcl_screen_policy.py first, in a PR of its own that
merges before it: the trusted job screens with main's policy, so a PR that adds both gets no plan. Rows main does not
yet use are allowed for that reason; the file is code-owned, so Benjamin reviews it. Only the pure tree, lexer and
grammar rules apply here; the overlay's diff-based rules need a PR and a base.
"""

from __future__ import annotations

from scripts.checks import _common, registry
from scripts.ci import terraform_hcl_screen, terraform_hcl_screen_policy

_REMEDY = (
    "use a form the screen lists, or first merge a PR that adds the row to scripts/ci/terraform_hcl_screen_policy.py "
    "(the trusted plan screens with main's policy)"
)


@registry.register("validate_trusted_plan_screen", owner="platform")
def validate_trusted_plan_screen(failed: list[str]) -> None:
    """Assert every policy-row root passes the trusted plan's static screen. See module docstring."""
    examined = 0
    for root_name, policy in sorted(terraform_hcl_screen_policy.POLICIES.items()):
        print(f"\n=== trusted-plan screen over {root_name} ===")
        root = _common.ROOT / root_name
        if not root.is_dir():
            print(f"  FAIL: {root_name} is missing")
            failed.append(f"trusted-plan-screen: {root_name} is missing, so nothing was screened")
            continue
        files, read_findings = terraform_hcl_screen.read_root(root)
        findings = sorted(
            set(read_findings + terraform_hcl_screen.screen_tree(files, policy)), key=lambda f: (f[1], f[2], f[0])
        )
        for rule, name, line in findings:
            print(f"  FAIL: {root_name}/{name}:{line} {rule}")
            failed.append(f"trusted-plan-screen: {root_name}/{name}:{line} {rule} -- {_REMEDY}")
        examined += len(files)
        if not findings:
            print(f"  PASS: {len(files)} file(s) screened clean")
    registry.examined(examined, unit="terraform_files")
