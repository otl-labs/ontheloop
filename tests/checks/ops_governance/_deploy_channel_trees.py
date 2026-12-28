"""Fixture trees for test_validate_deploy_channel_conformance.py: Terraform, contract and workflow text that agree.

Only that module uses them, so they sit beside it; a helper that a second module needs goes to tests/fixtures.
"""

from __future__ import annotations

from pathlib import Path

_TF_DECOUPLED = """
resource "aws_lambda_function" "writer" {
  function_name = "agent-platform-ducklake-writer"
  source_code_hash = try(filemd5("x.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}

resource "aws_lambda_function" "reader" {
  function_name = "agent-platform-ducklake-reader"
  source_code_hash = try(filemd5("y.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}
"""

_TF_COUPLED = """
resource "aws_lambda_function" "writer" {
  function_name = "agent-platform-ducklake-writer"
  source_code_hash = try(filemd5("x.zip"), null)
}

resource "aws_lambda_function" "reader" {
  function_name = "agent-platform-ducklake-reader"
  source_code_hash = try(filemd5("y.zip"), null)
}
"""

_TF_MIXED = """
resource "aws_lambda_function" "writer" {
  function_name = "agent-platform-ducklake-writer"
  source_code_hash = try(filemd5("x.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}

resource "aws_lambda_function" "reader" {
  function_name = "agent-platform-ducklake-reader"
  source_code_hash = try(filemd5("y.zip"), null)
}
"""

# A COUPLED resource preceding a decoupled one: a block that over-runs its closing brace
# absorbs the next resource's ignore_changes and the partial rollout disappears.
_TF_MIXED_COUPLED_FIRST = """
resource "aws_lambda_function" "writer" {
  function_name = "agent-platform-ducklake-writer"
  source_code_hash = try(filemd5("x.zip"), null)
}

resource "aws_lambda_function" "reader" {
  function_name = "agent-platform-ducklake-reader"
  source_code_hash = try(filemd5("y.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}
"""

# A nested environment/variables block that closes BEFORE the lifecycle block: a block that
# stops at the first inner closing brace loses the ignore_changes text entirely.
_TF_NESTED_BLOCK_DECOUPLED = """
resource "aws_lambda_function" "writer" {
  function_name = "agent-platform-ducklake-writer"
  source_code_hash = try(filemd5("x.zip"), null)

  environment {
    variables = {
      DUCKLAKE_STAGE = "prod"
    }
  }

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}
"""

_PROD_TF_DECOUPLED = """
resource "aws_lambda_function" "scheduled_agent_dispatcher" {
  function_name = "agent-platform-workflow-dispatcher"
  source_code_hash = try(filemd5("a.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}
"""

_PROD_TF_MIXED = """
resource "aws_lambda_function" "scheduled_agent_dispatcher" {
  function_name = "agent-platform-workflow-dispatcher"
  source_code_hash = try(filemd5("a.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}

resource "aws_lambda_function" "findings_processor" {
  function_name = "agent-platform-findings-processor"
  source_code_hash = try(filemd5("b.zip"), null)
}
"""

_BUILD_HEAD = """lambda_runtime: python3.12
deploy_targets:
  prod_functions:
    - agent-platform-workflow-dispatcher
  prod_awaiting_wiring: {}
  ducklake_function_zip_keys:
    agent-platform-ducklake-writer: lambda-packages/ducklake-writer.zip
    agent-platform-ducklake-reader: lambda-packages/ducklake-reader.zip
  ducklake_awaiting_wiring: {}
"""

_CHANNELS_COMPLETE = """
deploy_channels:
  ducklake_functions:
    root: terraform/personal
    channel_class: {ducklake_channel_class}
  prod_functions:
    root: terraform/personal
    channel_class: decoupled_build_pipeline
    governed_channel: .github/workflows/deploy-prod-lambdas.yml
    break_glass_only: "bin/venv-python -m scripts.build_lambda --deploy"
"""

_BUILD_LAMBDA_DECOUPLED = _BUILD_HEAD + _CHANNELS_COMPLETE.format(
    ducklake_channel_class="terraform_personal_ignore_changes_decoupled"
)
_BUILD_LAMBDA_COUPLED = _BUILD_HEAD + _CHANNELS_COMPLETE.format(ducklake_channel_class="terraform_personal_filemd5_coupled")

_BUILD_LAMBDA_PROD_CHANNELS_INCOMPLETE = (
    _BUILD_HEAD
    + """
deploy_channels:
  ducklake_functions:
    root: terraform/personal
    channel_class: terraform_personal_ignore_changes_decoupled
  prod_functions:
    root: terraform/personal
    channel_class: decoupled_build_pipeline
"""
)

_TAXONOMY_YAML_TEMPLATE = """conformance:
  ducklake_class: {ducklake_marker}
  prod_class: {prod_marker}
"""

_TAXONOMY_DECOUPLED = _TAXONOMY_YAML_TEMPLATE.format(ducklake_marker="DECOUPLED", prod_marker="DECOUPLED")
_TAXONOMY_COUPLED = _TAXONOMY_YAML_TEMPLATE.format(ducklake_marker="COUPLED", prod_marker="DECOUPLED")
_TAXONOMY_PROD_COUPLED = _TAXONOMY_YAML_TEMPLATE.format(ducklake_marker="DECOUPLED", prod_marker="COUPLED")
_TAXONOMY_DUCKLAKE_AMBIGUOUS = _TAXONOMY_YAML_TEMPLATE.format(ducklake_marker="UNKNOWN", prod_marker="DECOUPLED")
_TAXONOMY_PROD_AMBIGUOUS = _TAXONOMY_YAML_TEMPLATE.format(ducklake_marker="DECOUPLED", prod_marker="UNKNOWN")
# conformance: dict present but missing the class-specific key entirely -- the silent-pass shape
# a typed read that defaults on a missing key must NOT introduce (CFG-11 conversion).
_TAXONOMY_DUCKLAKE_MISSING_KEY = "conformance:\n  prod_class: DECOUPLED\n"
_TAXONOMY_PROD_MISSING_KEY = "conformance:\n  ducklake_class: DECOUPLED\n"


_DISPATCHER_TF_DECOUPLED = (
    'resource "aws_lambda_function" "workflow_dispatcher" {\n  lifecycle {\n    ignore_changes = [source_code_hash]\n  }\n}\n'
)


_RUNTIME_TF = (
    'resource "aws_lambda_layer_version" "l" {\n  compatible_runtimes = ["python3.12"]\n  runtime = "python3.12"\n}\n'
)
_MANIFEST = "functions:\n  - agent-platform-workflow-dispatcher\n"
_WORKFLOW = (
    "jobs:\n  x:\n    steps:\n      - run: python3 -m scripts.ci.deploy_gate freshness --channel prod --expected-sha S "
    "agent-platform-workflow-dispatcher\n"
    "      - run: aws lambda invoke --function-name agent-platform-workflow-dispatcher out\n"
)


def _write_tree(tmp_path: Path, tf: str, build_lambda: str, taxonomy: str, prod_tf: str = _PROD_TF_DECOUPLED) -> None:
    personal_dir = tmp_path / "terraform" / "personal"
    personal_dir.mkdir(parents=True, exist_ok=True)
    (personal_dir / "ducklake_lambdas.tf").write_text(tf, encoding="utf-8")
    (personal_dir / "scheduled_workflow_dispatch.tf").write_text(prod_tf, encoding="utf-8")
    (personal_dir / "runtime_copies.tf").write_text(_RUNTIME_TF, encoding="utf-8")
    (personal_dir / "notes.md").write_text('runtime = "python3.1"\n', encoding="utf-8")
    contracts_dir = tmp_path / "docs" / "contracts"
    contracts_dir.mkdir(parents=True, exist_ok=True)
    (contracts_dir / "build-lambda.yaml").write_text(build_lambda, encoding="utf-8")
    (contracts_dir / "environment-taxonomy.yaml").write_text(taxonomy, encoding="utf-8")
    manifest_dir = tmp_path / "src" / "lambdas" / "data-pipeline"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "manifest.yaml").write_text(_MANIFEST, encoding="utf-8")
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    (workflow_dir / "deploy-prod-lambdas.yml").write_text(_WORKFLOW, encoding="utf-8")


def _agreeing(tmp_path: Path) -> None:
    _write_tree(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)


def _put(tmp_path: Path, rel: Path | str, text: str) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sub(tmp_path: Path, rel: Path | str, old: str, new: str) -> None:
    path = tmp_path / rel
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
