"""rec-7631: the files that build, deploy and sign in to AWS have an owner line in .github/CODEOWNERS."""

from __future__ import annotations

import ast
import re
import subprocess
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks.ci_guards.validate_trusted_plan_environment import _expanded, _imported_paths, _owned, _repo_reader

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
APPLY_WORKFLOWS = ("terraform-apply-sandbox.yml", "reconcile.yml")
APPLY_ROLE = "role/agent-platform-github-ci-apply"
FOLDERS = (".github/workflows/*", ".github/actions/*", "terraform/personal/oidc*.tf")
IMPORTED = ("scripts/ci/", "scripts/build_lambda")
SIDE_CHECKOUT = ".dispatch-tooling/"
_CALLED_FILE = re.compile(r"(?<![\w.-])(scripts/[\w./-]+\.(?:py|sh))")
_CALLED_MODULE = re.compile(r"""(?<!\S)-[A-Za-z]*m(?:\s|\\\n)*["']?(scripts(?:\.\w+)+)""")
_ACTION_SHELL = re.compile(r"""(?:github\.action_path\s*\}\}|\$\{?GITHUB_ACTION_PATH\}?)["']?/([\w./-]+\.sh)""")


def _tracked() -> list[str]:
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
    return listed.stdout.splitlines()


def _calls(body: str) -> set[str]:
    code = re.sub(r"(?m)^\s*#.*$", "", body)
    return set(_CALLED_FILE.findall(code)) | {m.replace(".", "/") + ".py" for m in _CALLED_MODULE.findall(code)}


def _run_file(path: str) -> str:
    """The file python runs for this path: a package run by -m runs its __main__.py."""
    main = f"{path.removesuffix('.py')}/__main__.py"
    return main if not (ROOT / path).is_file() and (ROOT / main).is_file() else path


def _relative_imports(path: str, text: str) -> set[str]:
    """The files a Python file imports relatively, which _imported_paths leaves out."""
    if not path.endswith(".py"):
        return set()
    found: set[str] = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ImportFrom) and node.level:
            base = Path(path).parents[node.level - 1].joinpath(*(node.module or "").split("."))
            found |= {f"{p.as_posix()}.py" for p in [base, *(base / alias.name for alias in node.names)]}
    return {p for p in found if (ROOT / p).is_file()}


def _jobs() -> list[dict[str, Any]]:
    """The jobs that hold the apply role, and every job of the Lambda deploy workflows."""
    jobs = []
    for path in [*(WORKFLOWS / name for name in APPLY_WORKFLOWS), *sorted(WORKFLOWS.glob("deploy-*.yml"))]:
        found = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values()
        jobs += [job for job in found if path.name not in APPLY_WORKFLOWS or APPLY_ROLE in str(job)]
    return jobs


def _reader() -> Callable[[str], str | None]:
    """reconcile.yml runs its local action from a side checkout, which holds the same repository."""
    read = _repo_reader()
    return lambda rel: read(rel.removeprefix(SIDE_CHECKOUT))


def _scripts() -> set[str]:
    """The scripts those jobs call, in the workflow, its actions and their shell files, and the scripts/ci and
    build_lambda modules those scripts import."""
    read = _reader()
    called: set[str] = set()
    for job in _jobs():
        for kind, text, action in _expanded(job, read):
            if kind == "run":
                called |= _calls(text)
                if action:
                    for shell in _ACTION_SHELL.findall(text):
                        called |= _calls(read(f"{action}/{shell}") or "")
    called = {p for p in map(_run_file, called) if (ROOT / p).is_file()}
    todo = sorted(called)
    while todo:
        path = todo.pop()
        text = read(path) or ""
        imported = _imported_paths(text, read) | _relative_imports(path, text)
        found = {p for p in imported if p.startswith(IMPORTED)} - called
        called |= found
        todo += sorted(found)
    return called


def _paths() -> list[str]:
    in_folders = {p for p in _tracked() if any(fnmatch(p, f) for f in FOLDERS)}
    return sorted(in_folders | _scripts())


def _unowned(codeowners: str) -> list[str]:
    return [p for p in _paths() if not _owned(p, codeowners)]


def _codeowners() -> str:
    return (ROOT / ".github/CODEOWNERS").read_text(encoding="utf-8")


def test_build_and_deploy_paths_need_the_owners_review() -> None:
    assert {"scripts/ci/deploy_gate.py", "scripts/ci/approval_page.py", "scripts/build_lambda_deploy.py"} <= _scripts()
    assert _unowned(_codeowners()) == []


@pytest.mark.parametrize(
    ("line", "path"),
    [
        ("/.github/workflows/ ", ".github/workflows/ci.yml"),
        ("/.github/actions/ ", ".github/actions/deterministic-guard/action.yml"),
        ("/terraform/personal/oidc*.tf ", "terraform/personal/oidc_ci_roles.tf"),
        ("/scripts/ci/convergence_precondition.sh ", "scripts/ci/convergence_precondition.sh"),
        ("/scripts/ci/approval_page.py ", "scripts/ci/approval_page.py"),
        ("/scripts/ci/ducklake_inputs.py ", "scripts/ci/ducklake_inputs.py"),
        ("/scripts/ci/deploy_gate.py ", "scripts/ci/deploy_gate.py"),
        ("/scripts/build_lambda*.py ", "scripts/build_lambda_deploy.py"),
    ],
)
def test_a_dropped_owner_line_is_named(line: str, path: str) -> None:
    kept = "\n".join(row for row in _codeowners().splitlines() if not row.startswith(line))
    assert path in _unowned(kept)


@pytest.mark.parametrize(
    "body",
    [
        "python -m scripts.ci.x",
        "python -Im scripts.ci.x",
        "python -mscripts.ci.x",
        'python -m "scripts.ci.x"',
        "python -m \\\n  scripts.ci.x",
    ],
)
def test_every_spelling_of_a_module_run_is_read(body: str) -> None:
    assert _calls(body) == {"scripts/ci/x.py"}


@pytest.mark.parametrize(
    "body",
    ["bash ${{ github.action_path }}/a/x.sh", 'bash "${{ github.action_path }}"/a/x.sh', "bash $GITHUB_ACTION_PATH/a/x.sh"],
)
def test_every_spelling_of_an_action_shell_file_is_read(body: str) -> None:
    assert _ACTION_SHELL.findall(body) == ["a/x.sh"]


def test_a_package_run_and_a_relative_import_are_followed() -> None:
    assert _run_file("scripts/backlog_health.py") == "scripts/backlog_health/__main__.py"
    assert "scripts/ci/reconcile_target.py" in _relative_imports("scripts/ci/x.py", "from . import reconcile_target")


def test_the_side_checkouts_local_action_is_read() -> None:
    job = {"steps": [{"uses": f"./{SIDE_CHECKOUT}.github/actions/build-ducklake-artifacts"}]}
    assert [kind for kind, _, _ in _expanded(job, _reader()) if kind == "run"]
