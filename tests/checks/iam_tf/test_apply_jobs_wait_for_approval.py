"""Every job that signs in with the Terraform apply role runs in the approval Environment."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
ROLE = "agent-platform-github-ci-apply"
ACCOUNT = "${{ secrets.AWS_ACCOUNT_ID }}"
ENVIRONMENT = "tf-gated-apply"


def _files(root: Path) -> list[Path]:
    """GitHub loads both spellings, .yml and .yaml."""
    return sorted(path for path in (root / ".github").rglob("*") if path.suffix in {".yml", ".yaml"})


def _job_roles(job: dict) -> list[str]:
    return [str((step.get("with") or {}).get("role-to-assume", "")) for step in job.get("steps") or []]


def _apply_jobs(root: Path) -> dict[str, dict]:
    found = {}
    for path in _files(root):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            if any(ROLE in role for role in _job_roles(job)):
                found[f"{path.name}:{name}"] = job
    return found


def _unapproved(root: Path) -> list[str]:
    """Only the plain spelling passes: the mapping form, an expression and another name are all refused."""
    return [name for name, job in _apply_jobs(root).items() if job.get("environment") != ENVIRONMENT]


def _stray_mentions(root: Path) -> int:
    """Lines that name the role outside a comment, less the sign-in steps that _apply_jobs reads."""
    lines = [line for path in _files(root) for line in path.read_text(encoding="utf-8").splitlines()]
    named = sum(ROLE in line and not line.lstrip().startswith("#") for line in lines)
    return named - sum(ROLE in role for job in _apply_jobs(root).values() for role in _job_roles(job))


def _unreadable(root: Path) -> list[str]:
    """role-to-assume values whose role name the file does not spell out, as a literal or a choice on the event's name."""
    bad = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            value = node.get("role-to-assume")
            for text in re.findall(r"\$\{\{(.*?)\}\}", str(value).replace(ACCOUNT, "")):
                if (
                    re.findall(r"[\w-]+\s*[.(\[]", re.sub(r"'[^']*'", "", text)) != ["github."]
                    or "github.event_name" not in text
                ):
                    bad.append(str(value))
        for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else []:
            walk(child)

    for path in _files(root):
        walk(yaml.safe_load(path.read_text(encoding="utf-8")))
    return bad


def test_every_apply_job_runs_in_the_approval_environment() -> None:
    jobs = _apply_jobs(ROOT)
    assert "terraform-apply-sandbox.yml:gated-apply" in jobs and len(jobs) >= 3
    assert not any(name.startswith("reconcile.yml:") for name in jobs)
    assert _unapproved(ROOT) == []
    for name, job in _apply_jobs(ROOT).items():
        runs = [str(step.get("run", "")) for step in job["steps"]]
        sign_in = next(i for i, role in enumerate(_job_roles(job)) if ROLE in role)
        assert any("environment_reviewer_preflight" in run for run in runs[:sign_in]), name


def test_every_mention_of_the_role_is_a_sign_in_step() -> None:
    assert _stray_mentions(ROOT) == 0


def test_every_role_name_is_spelled_out() -> None:
    assert _unreadable(ROOT) == []


@pytest.mark.parametrize(
    ("file", "environment", "role", "counts"),
    [
        ("workflows/a.yml", f"environment: {ENVIRONMENT}", f"role/{ROLE}", (0, 0, 0)),
        ("workflows/a.yml", "", f"role/{ROLE}", (1, 0, 0)),
        ("workflows/a.yaml", "", f"role/{ROLE}", (1, 0, 0)),
        ("workflows/a.yml", f"environment: {{name: {ENVIRONMENT}}}", f"role/{ROLE}", (1, 0, 0)),
        ("workflows/a.yml", "environment: ${{ inputs.e }}", f"role/{ROLE}", (1, 0, 0)),
        ("workflows/a.yml", "", f"role/${{{{ github.event_name == 'push' && '{ROLE}' || 'other' }}}}", (1, 0, 0)),
        ("workflows/a.yml", "", "role/${{ inputs.role }}", (0, 0, 1)),
        ("workflows/a.yml", "", "role/agent-platform-${{ format('{0}', 'github-ci-apply') }}", (0, 0, 1)),
        ("workflows/a.yml", "", "${{ vars.ROLE_ARN }}", (0, 0, 1)),
        ("workflows/a.yml", f"env: {{ROLE: {ROLE}}}", "role/other", (0, 1, 0)),
        ("actions/a/action.yml", "", f"role/{ROLE}", (0, 1, 0)),
        ("workflows/a.yml", "", "role/other", (0, 0, 0)),
    ],
)
def test_each_spelling_has_its_outcome(tmp_path: Path, file: str, environment: str, role: str, counts: tuple) -> None:
    """counts: jobs without the approval, mentions outside a sign-in step, role names the file does not spell out."""
    path = tmp_path / ".github" / file
    path.parent.mkdir(parents=True)
    steps = f'      - with:\n          role-to-assume: "arn:aws:iam::{ACCOUNT}:{role}"\n'
    head = (
        "runs:\n    steps:\n" if "actions" in file else f"jobs:\n  a:\n    {environment or 'timeout-minutes: 1'}\n    steps:\n"
    )
    path.write_text(head + steps, encoding="utf-8")
    assert (len(_unapproved(tmp_path)), _stray_mentions(tmp_path), len(_unreadable(tmp_path))) == counts
