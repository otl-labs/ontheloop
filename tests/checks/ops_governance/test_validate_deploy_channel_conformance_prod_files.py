"""The prod class scans scheduled_workflow_dispatch.tf only: a stray prod_lambdas.tf is no longer read (Decision 302)."""

from __future__ import annotations

from pathlib import Path

from scripts.checks.ops_governance.validate_deploy_channel_conformance import validate_deploy_channel_conformance
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

_DISP = "agent-platform-workflow-dispatcher"
_DUCKLAKE_TF = (
    'resource "aws_lambda_function" "writer" {\n  function_name = "agent-platform-ducklake-writer"\n'
    "  lifecycle {\n    ignore_changes = [source_code_hash]\n  }\n}\n"
)
_DISPATCHER_TF = (
    f'resource "aws_lambda_function" "d" {{\n  function_name = "{_DISP}"\n'
    "  lifecycle {\n    ignore_changes = [source_code_hash]\n  }\n}\n"
)
_COUPLED_STRAY_TF = 'resource "aws_lambda_function" "stray" {\n  function_name = "agent-platform-stray"\n}\n'
_BUILD_LAMBDA = (
    "lambda_runtime: python3.12\ndeploy_targets:\n  prod_functions:\n    - " + _DISP + "\n"
    "deploy_channels:\n  ducklake_functions:\n    root: terraform/personal\n"
    "    channel_class: terraform_personal_ignore_changes_decoupled\n"
    "  prod_functions:\n    root: terraform/personal\n    channel_class: decoupled_build_pipeline\n"
    "    governed_channel: .github/workflows/deploy-prod-lambdas.yml\n"
    '    break_glass_only: "bin/venv-python -m scripts.build_lambda --deploy"\n'
)
_TAXONOMY = "conformance:\n  ducklake_class: DECOUPLED\n  prod_class: DECOUPLED\n"
_WORKFLOW = (
    "jobs:\n  x:\n    steps:\n      - run: python3 -m scripts.ci.deploy_gate freshness --channel prod --expected-sha S "
    f"{_DISP}\n      - run: aws lambda invoke --function-name {_DISP} out\n"
)
_RUNTIME_TF = (
    'resource "aws_lambda_layer_version" "l" {\n  compatible_runtimes = ["python3.12"]\n  runtime = "python3.12"\n}\n'
)


def _tree(root: Path) -> Path:
    files = {
        "terraform/personal/ducklake_lambdas.tf": _DUCKLAKE_TF,
        "terraform/personal/scheduled_workflow_dispatch.tf": _DISPATCHER_TF,
        "terraform/personal/runtime_copies.tf": _RUNTIME_TF,
        "docs/contracts/build-lambda.yaml": _BUILD_LAMBDA,
        "docs/contracts/environment-taxonomy.yaml": _TAXONOMY,
        "src/lambdas/data-pipeline/manifest.yaml": f"functions:\n  - {_DISP}\n",
        ".github/workflows/deploy-prod-lambdas.yml": _WORKFLOW,
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    validate_deploy_channel_conformance(failed)
    return failed


def test_baseline_tree_passes(fixture_project: Path) -> None:
    assert _run(_tree(fixture_project)) == []


def test_stray_coupled_prod_lambdas_tf_is_not_scanned(fixture_project: Path) -> None:
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / "prod_lambdas.tf").write_text(_COUPLED_STRAY_TF, encoding="utf-8")
    assert _run(root) == []


def test_absent_dispatcher_file_names_only_that_file(fixture_project: Path) -> None:
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / "scheduled_workflow_dispatch.tf").unlink()
    failed = _run(root)
    assert any("no aws_lambda_function resources found" in f for f in failed)
    assert not any("prod_lambdas.tf" in f for f in failed)
