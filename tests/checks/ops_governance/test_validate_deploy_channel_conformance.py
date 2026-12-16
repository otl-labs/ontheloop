"""Tests for validate_deploy_channel_conformance() (Decision 104, Decision 125/126, T2.43).

VP step 1: a canned channel_class<->ignore_changes mismatch fixture asserts the check
FAILS (proves it is behavioural, not vacuous); a matching-state fixture asserts it PASSES.

Every test writes BOTH the ducklake AND the prod class fixtures (via _write's defaults) so a
scenario targeting one class doesn't spuriously fail on the other, unless the test is
specifically exercising a prod-class (or ducklake-class) mismatch.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks.ops_governance.validate_deploy_channel_conformance import (
    _actual_decoupled_state,
    _doc_state_from_channel_class,
    _extract_function_blocks,
    _prod_channels_complete,
    _taxonomy_state,
    validate_deploy_channel_conformance,
)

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

resource "aws_lambda_function" "findings_processor" {
  function_name = "agent-platform-findings-processor"
  source_code_hash = try(filemd5("b.zip"), null)

  lifecycle {
    ignore_changes = [source_code_hash]
  }
}
"""

_PROD_TF_COUPLED = """
resource "aws_lambda_function" "scheduled_agent_dispatcher" {
  function_name = "agent-platform-workflow-dispatcher"
  source_code_hash = try(filemd5("a.zip"), null)
}

resource "aws_lambda_function" "findings_processor" {
  function_name = "agent-platform-findings-processor"
  source_code_hash = try(filemd5("b.zip"), null)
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
"""

_BUILD_LAMBDA_CHANNELS_COMPLETE = (
    _BUILD_HEAD
    + """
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
)

_BUILD_LAMBDA_DECOUPLED = _BUILD_LAMBDA_CHANNELS_COMPLETE.format(
    ducklake_channel_class="terraform_personal_ignore_changes_decoupled"
)
_BUILD_LAMBDA_COUPLED = _BUILD_LAMBDA_CHANNELS_COMPLETE.format(ducklake_channel_class="terraform_personal_filemd5_coupled")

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


def _run_check(tmp_path: Path) -> list[str]:
    with patch("scripts.checks._common.ROOT", tmp_path):
        failed: list[str] = []
        validate_deploy_channel_conformance(failed)
    return failed


class TestValidateDeployChannelConformance:
    def _write(
        self,
        tmp_path: Path,
        tf: str,
        build_lambda: str,
        taxonomy: str,
        prod_tf: str = _PROD_TF_DECOUPLED,
    ) -> None:
        _write_tree(tmp_path, tf, build_lambda, taxonomy, prod_tf)

    def _run(self, tmp_path: Path) -> list[str]:
        return _run_check(tmp_path)

    def test_matching_decoupled_state_passes(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
        assert self._run(tmp_path) == []

    def test_matching_coupled_state_passes(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_COUPLED, _BUILD_LAMBDA_COUPLED, _TAXONOMY_COUPLED)
        assert self._run(tmp_path) == []

    def test_stale_build_lambda_channel_class_fails(self, tmp_path: Path) -> None:
        """Actual state is decoupled but build-lambda.yaml still claims coupled -- the #544 drift class."""
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_COUPLED, _TAXONOMY_DECOUPLED)
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "build-lambda.yaml" in failed[0]
        assert "decoupled" in failed[0] and "coupled" in failed[0]

    @pytest.mark.parametrize(
        ("taxonomy", "expected"),
        [
            (_TAXONOMY_COUPLED, "environment-taxonomy.yaml"),
            (_TAXONOMY_DUCKLAKE_AMBIGUOUS, "ambiguous"),
            (_TAXONOMY_PROD_COUPLED, "prod"),
            (_TAXONOMY_PROD_AMBIGUOUS, "ambiguous"),
            (_TAXONOMY_PROD_MISSING_KEY, "conformance.prod_class"),
        ],
    )
    def test_taxonomy_marker_cases_fail(self, tmp_path: Path, taxonomy: str, expected: str) -> None:
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, taxonomy)
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "environment-taxonomy.yaml" in failed[0]
        assert expected in failed[0]

    def test_ducklake_missing_conformance_key_fails(self, tmp_path: Path) -> None:
        """conformance.ducklake_class is absent entirely -- a typed read that silently defaults on
        a missing key would be a vacuous pass; this must FAIL loudly instead."""
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DUCKLAKE_MISSING_KEY)
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "environment-taxonomy.yaml" in failed[0]
        assert "conformance.ducklake_class" in failed[0]

    def test_no_ducklake_functions_found_fails(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
        (tmp_path / "terraform" / "personal" / "ducklake_lambdas.tf").unlink()
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "no aws_lambda_function resources found" in failed[0]

    def test_partial_rollout_fails(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_MIXED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "partial rollout" in failed[0]

    # --- prod class (T2.43) ---

    def test_dispatcher_tf_without_ignore_changes_fails_the_prod_class(self, tmp_path: Path) -> None:
        """scheduled_workflow_dispatch.tf is the only prod file: a function there lacking ignore_changes is COUPLED."""
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
        (tmp_path / "terraform" / "personal" / "scheduled_workflow_dispatch.tf").write_text(
            f'resource "aws_lambda_function" "workflow_dispatcher" {{\n  function_name = "{_DISP}"\n}}\n',
            encoding="utf-8",
        )
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "claims DECOUPLED" in failed[0]
        assert "prod" in failed[0]

    def test_dispatcher_tf_with_ignore_changes_passes_the_prod_class(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
        named = _DISPATCHER_TF_DECOUPLED.replace('"workflow_dispatcher" {', f'"d" {{\n  function_name = "{_DISP}"', 1)
        tf = named + _DISPATCHER_TF_DECOUPLED
        (tmp_path / "terraform" / "personal" / "scheduled_workflow_dispatch.tf").write_text(tf, encoding="utf-8")
        assert self._run(tmp_path) == []

    def test_prod_matching_decoupled_state_passes(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED, prod_tf=_PROD_TF_DECOUPLED)
        assert self._run(tmp_path) == []

    def test_prod_no_functions_found_fails(self, tmp_path: Path) -> None:
        """scheduled_workflow_dispatch.tf absent entirely -- cannot determine the prod class's actual state."""
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
        (tmp_path / "terraform" / "personal" / "scheduled_workflow_dispatch.tf").unlink()
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "no aws_lambda_function resources found" in failed[0]
        assert "prod" in failed[0]

    def test_prod_partial_rollout_fails(self, tmp_path: Path) -> None:
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED, prod_tf=_PROD_TF_MIXED)
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "partial rollout" in failed[0]
        assert "prod" in failed[0]

    def test_prod_missing_governed_channel_fails(self, tmp_path: Path) -> None:
        """build-lambda.yaml deploy_channels.prod_functions is missing governed_channel/
        break_glass_only -- the completeness check (distinct from the channel_class comparison,
        since decoupled_build_pipeline doesn't use the _decoupled/_coupled suffix convention)."""
        self._write(
            tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_PROD_CHANNELS_INCOMPLETE, _TAXONOMY_DECOUPLED, prod_tf=_PROD_TF_DECOUPLED
        )
        failed = self._run(tmp_path)
        assert len(failed) == 1
        assert "deploy_channels.prod_functions" in failed[0]
        assert "governed_channel" in failed[0]

    def test_prod_and_ducklake_mismatches_both_reported(self, tmp_path: Path) -> None:
        """A single run can surface BOTH a ducklake-class failure and a prod-class failure --
        the two classes' checks are independent, not short-circuiting on the first failure."""
        self._write(tmp_path, _TF_DECOUPLED, _BUILD_LAMBDA_COUPLED, _TAXONOMY_PROD_COUPLED, prod_tf=_PROD_TF_DECOUPLED)
        failed = self._run(tmp_path)
        assert len(failed) == 2
        assert any("build-lambda.yaml" in f for f in failed)
        assert any("prod" in f and "environment-taxonomy.yaml" in f for f in failed)

    # --- error/edge branches on the private read helpers (direct unit calls) ---

    def test_actual_decoupled_state_read_error_fails(self, tmp_path: Path) -> None:
        """A glob-matched .tf path that cannot be read as text (here: a directory, not a file)
        hits the OSError branch."""
        personal_dir = tmp_path / "terraform" / "personal"
        (personal_dir / "ducklake_broken.tf").mkdir(parents=True, exist_ok=True)
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            result = _actual_decoupled_state(failed)
        assert result is None
        assert any("cannot read" in f for f in failed)

    def test_doc_state_from_channel_class_read_error_fails(self, tmp_path: Path) -> None:
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "build-lambda.yaml").write_text("deploy_channels: [unterminated", encoding="utf-8")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            result = _doc_state_from_channel_class(failed)
        assert result is None
        assert any("cannot read/parse" in f for f in failed)

    def test_doc_state_from_channel_class_missing_key_fails(self, tmp_path: Path) -> None:
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "build-lambda.yaml").write_text(
            "deploy_channels:\n  ducklake_functions:\n    root: x\n", encoding="utf-8"
        )
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            result = _doc_state_from_channel_class(failed)
        assert result is None
        assert any("missing deploy_channels.ducklake_functions.channel_class" in f for f in failed)

    def test_doc_state_from_channel_class_ambiguous_suffix_fails(self, tmp_path: Path) -> None:
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "build-lambda.yaml").write_text(
            "deploy_channels:\n  ducklake_functions:\n    channel_class: something_else\n", encoding="utf-8"
        )
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            result = _doc_state_from_channel_class(failed)
        assert result is None
        assert any("does not end in" in f for f in failed)

    def test_prod_channels_complete_read_error_fails(self, tmp_path: Path) -> None:
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "build-lambda.yaml").write_text("deploy_channels: [unterminated", encoding="utf-8")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            result = _prod_channels_complete(failed)
        assert result is False
        assert any("cannot read/parse" in f for f in failed)

    def test_taxonomy_state_read_error_fails(self, tmp_path: Path) -> None:
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "environment-taxonomy.yaml").write_text("conformance: [unterminated", encoding="utf-8")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            result = _taxonomy_state(failed)
        assert result is None
        assert any("cannot read/parse" in f for f in failed)


class TestDeployChannelBlockExtraction:
    """Brace-depth block extraction and the PASS line; own helpers (Decision 131)."""

    @staticmethod
    def _write(tmp_path: Path, tf: str, prod_tf: str = _PROD_TF_DECOUPLED) -> None:
        _write_tree(tmp_path, tf, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED, prod_tf)

    @staticmethod
    def _run(tmp_path: Path) -> list[str]:
        return _run_check(tmp_path)

    def test_coupled_first_partial_rollout_is_still_reported(self, tmp_path: Path) -> None:
        """A COUPLED resource preceding a decoupled one is still a partial rollout -- a block
        running past its closing brace would swallow the next resource's ignore_changes."""
        self._write(tmp_path, _TF_MIXED_COUPLED_FIRST)
        failed = self._run(tmp_path)
        assert len(failed) == 1, f"Expected exactly one failure but got: {failed}"
        assert "1/2 ducklake" in failed[0]
        assert "partial rollout" in failed[0]

    def test_nested_block_does_not_truncate_the_resource_block(self) -> None:
        """The extracted block spans to the OUTER closing brace, so text sitting after an
        inner block that closes first is still part of it."""
        blocks = _extract_function_blocks(_TF_NESTED_BLOCK_DECOUPLED)
        assert sorted(blocks) == ["writer"]
        assert "ignore_changes = [source_code_hash]" in blocks["writer"]

    def test_nested_block_resource_reads_as_decoupled_end_to_end(self, tmp_path: Path) -> None:
        """End-to-end companion: the nested-block resource still reads as decoupled, so the
        structural claim above is tied to the conformance verdict it feeds."""
        self._write(tmp_path, _TF_NESTED_BLOCK_DECOUPLED)
        assert self._run(tmp_path) == []

    def test_agreeing_state_prints_the_pass_line(self, tmp_path: Path, capsys) -> None:
        """The PASS line is printed only when the run added no failures."""
        self._write(tmp_path, _TF_DECOUPLED)
        failed = self._run(tmp_path)
        assert failed == []
        assert "PASS: docs and terraform/personal agree" in capsys.readouterr().out


_PERSONAL = Path("terraform") / "personal"
_WF = Path(".github") / "workflows" / "deploy-prod-lambdas.yml"
_DISP = "agent-platform-workflow-dispatcher"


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


_RT = _PERSONAL / "runtime_copies.tf"
_BL = Path("docs") / "contracts" / "build-lambda.yaml"
_MANIFEST_PATH = Path("src") / "lambdas" / "data-pipeline" / "manifest.yaml"


_RUNTIME_CASES = [
    ("agree", lambda t: None, None),
    ("runtime", lambda t: _sub(t, _RT, 'runtime = "python3.12"', 'runtime = "python3.13"'), "runtime_copies.tf"),
    ("compat", lambda t: _sub(t, _RT, '["python3.12"]', '["python3.12", "python3.13"]'), "runtime_copies.tf"),
    (
        "multiline",
        lambda t: _put(
            t, _RT, 'resource "x" "y" {\n  compatible_runtimes = [\n    "python3.12",\n    "python3.11",\n  ]\n}\n'
        ),
        "runtime_copies.tf",
    ),
    ("local", lambda t: _put(t, _RT, 'resource "x" "y" {\n  runtime = local.x\n}\n'), "runtime_copies.tf"),
    ("missing-key", lambda t: _sub(t, _BL, "lambda_runtime: python3.12\n", ""), "lambda_runtime"),
    ("malformed", lambda t: _sub(t, _BL, "lambda_runtime: python3.12", "lambda_runtime: python3"), "lambda_runtime"),
    ("none", lambda t: (t / _RT).unlink(), "no Lambda runtime found"),
    ("tf-json", lambda t: _put(t, "terraform/personal/x.tf.json", "{}"), "x.tf.json"),
    ("contract-unparseable", lambda t: _put(t, _BL, "lambda_runtime: [unterminated"), "cannot read/parse"),
]


@pytest.mark.parametrize(("mutate", "expected"), [c[1:] for c in _RUNTIME_CASES], ids=[c[0] for c in _RUNTIME_CASES])
def test_lambda_runtime_copies_equal_contract(tmp_path: Path, mutate, expected: str | None) -> None:
    _agreeing(tmp_path)
    mutate(tmp_path)
    failed = _run_check(tmp_path)
    if expected is None:
        assert failed == []
    else:
        assert any(expected in f for f in failed), failed


_LOCAL_TF = (
    'locals {\n  disp = "agent-platform-workflow-dispatcher"\n}\n'
    'resource "aws_lambda_function" "d" {\n  function_name = local.disp\n'
    "  lifecycle {\n    ignore_changes = [source_code_hash]\n  }\n}\n"
)
_LOCAL_TWICE_TF = _LOCAL_TF + 'locals {\n  disp = "agent-platform-other"\n}\n'
_PROD_TF_PATH = _PERSONAL / "scheduled_workflow_dispatch.tf"

_NAME_CASES = [
    ("agree", lambda t: None, None),
    ("manifest", lambda t: _sub(t, _MANIFEST_PATH, _DISP, _DISP + "x"), "manifest.yaml"),
    ("freshness", lambda t: _sub(t, _WF, "S " + _DISP, "S " + _DISP + "x"), "deploy-prod-lambdas.yml"),
    ("tf-name", lambda t: _sub(t, _PROD_TF_PATH, _DISP, _DISP + "x"), "prod Terraform"),
    ("fn-var-quoted", lambda t: _sub(t, _WF, "--function-name " + _DISP, '--function-name "$FN"'), "--function-name"),
    ("fn-var-equals", lambda t: _sub(t, _WF, "--function-name " + _DISP, "--function-name=$FN"), "--function-name"),
    (
        "fn-other",
        lambda t: _sub(t, _WF, "--function-name " + _DISP, "--function-name agent-platform-other"),
        "agent-platform-other",
    ),
    ("local-resolves", lambda t: _put(t, _PROD_TF_PATH, _LOCAL_TF), None),
    ("local-twice", lambda t: _put(t, _PROD_TF_PATH, _LOCAL_TWICE_TF), "unresolved or ambiguous"),
    ("manifest-unparseable", lambda t: _put(t, _MANIFEST_PATH, "functions: [unterminated"), "cannot read/parse"),
    ("workflow-missing", lambda t: (t / _WF).unlink(), "missing or unreadable"),
    ("no-freshness-line", lambda t: _put(t, _WF, "jobs: {}\n"), "no 'deploy_gate freshness"),
    ("empty", lambda t: _sub(t, _BL, "  prod_functions:\n    - " + _DISP + "\n", "  prod_functions: []\n"), "prod_functions"),
]


@pytest.mark.parametrize(("mutate", "expected"), [c[1:] for c in _NAME_CASES], ids=[c[0] for c in _NAME_CASES])
def test_prod_function_name_copies_equal_contract(tmp_path: Path, mutate, expected: str | None) -> None:
    _agreeing(tmp_path)
    mutate(tmp_path)
    failed = _run_check(tmp_path)
    if expected is None:
        assert failed == []
    else:
        assert any(expected in f for f in failed), failed


@pytest.mark.parametrize("name", ["runtime_copies.tf", "scheduled_workflow_dispatch.tf"])
def test_copy_legs_fail_closed_on_unreadable_terraform(tmp_path: Path, monkeypatch, name: str) -> None:
    _agreeing(tmp_path)
    real = Path.read_text

    def read_text(self: Path, *args, **kwargs):
        if self.name == name:
            raise OSError("boom")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert any("cannot read" in f and name in f for f in _run_check(tmp_path))
