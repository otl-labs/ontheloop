"""The prod class is every terraform/personal/*.tf outside ducklake*.tf: a stray function in any of them fails (rec-6213)."""

from __future__ import annotations

from pathlib import Path

import pytest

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
    "  ducklake_function_zip_keys:\n    agent-platform-ducklake-writer: lambda-packages/ducklake-writer.zip\n"
    "  ducklake_awaiting_wiring: {}\n"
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


def _stray(name_expr: str) -> str:
    return _DISPATCHER_TF.replace('"d"', '"stray"').replace(f'"{_DISP}"', name_expr)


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


_DIFFER = f"prod Terraform function_names ['agent-platform-stray', '{_DISP}'] differ from prod_functions ['{_DISP}']"
_NAMES_TF = 'locals {\n  stray = "agent-platform-stray"\n}\n'


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"prod_lambdas.tf": _COUPLED_STRAY_TF}, ["partial rollout", _DIFFER]),
        ({"new.tf": _stray('"agent-platform-stray"')}, [_DIFFER]),
        ({"new.tf": _stray("local.stray"), "names.tf": _NAMES_TF}, [_DIFFER]),
        ({"new.tf": _stray("each.value")}, ["unresolved or ambiguous"]),
        (
            {"ducklake_new.tf": _stray('"agent-platform-stray"')},
            ["ducklake function agent-platform-stray (ducklake_new.tf) is"],
        ),
    ],
    ids=["coupled", "literal", "local-in-another-file", "unresolved", "ducklake-file-is-not-prod"],
)
def test_stray_function_in_another_file_fails(fixture_project: Path, files: dict[str, str], expected: list[str]) -> None:
    root = _tree(fixture_project)
    for name, text in files.items():
        (root / "terraform" / "personal" / name).write_text(text, encoding="utf-8")
    failed = _run(root)
    assert len(failed) == len(expected), failed
    assert all(text in failure for text, failure in zip(expected, failed, strict=True)), failed


def test_absent_dispatcher_file_names_only_that_file(fixture_project: Path) -> None:
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / "scheduled_workflow_dispatch.tf").unlink()
    failed = _run(root)
    assert any("no aws_lambda_function resources found" in f for f in failed)
    assert not any("prod_lambdas.tf" in f for f in failed)
