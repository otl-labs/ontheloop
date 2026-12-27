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

from scripts.checks.ops_governance._deploy_channel_tf import lambda_functions
from scripts.checks.ops_governance.validate_deploy_channel_conformance import (
    _actual_decoupled_state,
    _doc_state_from_channel_class,
    _prod_channels_complete,
    _taxonomy_state,
    validate_deploy_channel_conformance,
)
from scripts.ci.terraform_hcl_lexer import lex
from tests.checks.ops_governance._deploy_channel_trees import (
    _BUILD_LAMBDA_COUPLED,
    _BUILD_LAMBDA_DECOUPLED,
    _BUILD_LAMBDA_PROD_CHANNELS_INCOMPLETE,
    _DISPATCHER_TF_DECOUPLED,
    _PROD_TF_DECOUPLED,
    _PROD_TF_MIXED,
    _TAXONOMY_COUPLED,
    _TAXONOMY_DECOUPLED,
    _TAXONOMY_DUCKLAKE_AMBIGUOUS,
    _TAXONOMY_DUCKLAKE_MISSING_KEY,
    _TAXONOMY_PROD_AMBIGUOUS,
    _TAXONOMY_PROD_COUPLED,
    _TAXONOMY_PROD_MISSING_KEY,
    _TF_COUPLED,
    _TF_DECOUPLED,
    _TF_MIXED,
    _TF_MIXED_COUPLED_FIRST,
    _TF_NESTED_BLOCK_DECOUPLED,
    _agreeing,
    _put,
    _sub,
    _write_tree,
)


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

    def test_comment_only_ignore_changes_not_counted_as_decoupled(self, tmp_path: Path) -> None:
        """A comment or a string that names ignore_changes does not decouple the function it sits in (rec-2662)."""
        for line in ("# TODO: add ignore_changes = [source_code_hash]", 'description = "ignore_changes = [source_code_hash]"'):
            tf = _TF_COUPLED.replace("  source_code_hash = try", f"  {line}\n  source_code_hash = try")
            self._write(tmp_path, tf, _BUILD_LAMBDA_DECOUPLED, _TAXONOMY_DECOUPLED)
            failed = self._run(tmp_path)
            assert len(failed) == 2, failed
            assert all("terraform/personal is actually coupled" in f for f in failed)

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
        _list_everywhere(tmp_path, "agent-platform-findings-processor")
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
        """The block spans to the OUTER closing brace, so a lifecycle block sitting after an
        inner block that closes first is still part of it."""
        assert [(f.label, f.decoupled) for f in lambda_functions(lex(_TF_NESTED_BLOCK_DECOUPLED))] == [("writer", True)]

    def test_nested_block_resource_reads_as_decoupled_end_to_end(self, tmp_path: Path) -> None:
        """End-to-end companion: the nested-block resource still reads as decoupled, so the
        structural claim above is tied to the conformance verdict it feeds."""
        self._write(tmp_path, _TF_NESTED_BLOCK_DECOUPLED)
        _sub(tmp_path, _BL, f"    {_READER}: lambda-packages/ducklake-reader.zip\n", "")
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
    ("workflow-not-utf8", lambda t: (t / _WF).write_bytes(b"\xff\n"), "missing or unreadable"),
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


def _list_everywhere(tmp_path: Path, name: str) -> None:
    """List a second prod function in the contract, the manifest and the workflow's freshness line."""
    _sub(tmp_path, _BL, f"    - {_DISP}\n", f"    - {_DISP}\n    - {name}\n")
    _sub(tmp_path, _MANIFEST_PATH, f"  - {_DISP}\n", f"  - {_DISP}\n  - {name}\n")
    _sub(tmp_path, _WF, f"S {_DISP}\n", f"S {_DISP} {name}\n")


_X = "agent-platform-extra"
_READER = "agent-platform-ducklake-reader"
_NEW_TF = _PERSONAL / "ducklake_new.tf"
_NONE_WAIT = "  ducklake_awaiting_wiring: {}\n"
_NEITHER = "declared in Terraform but in neither ducklake_function_zip_keys nor ducklake_awaiting_wiring"


def _new(name_expr: str = f'"{_X}"') -> str:
    return _PROD_TF_DECOUPLED.replace(f'"{_DISP}"', name_expr).replace("scheduled_agent_dispatcher", "extra")


def _wait(tmp_path: Path, name: str = _X, entry: str = '{rec: rec-1, declared: "2026-12-24"}') -> None:
    _sub(tmp_path, _BL, _NONE_WAIT, f"  ducklake_awaiting_wiring:\n    {name}: {entry}\n")


def _map(tmp_path: Path, name: str = _X) -> None:
    _sub(tmp_path, _BL, _NONE_WAIT, f"    {name}: lambda-packages/x.zip\n{_NONE_WAIT}")


def _all(*steps):
    return lambda t: [step(t) for step in steps]


def _add(t: Path) -> None:
    _put(t, _NEW_TF, _new())


_BAD_ENTRY = f"{_X} (ducklake_new.tf) must hold exactly rec"
_BAD_SHAPE = "ducklake_awaiting_wiring mapping"
_DUCKLAKE_CASES = [
    ("agree", lambda t: None, []),
    ("stray-in-terraform", _add, [f"{_X} (ducklake_new.tf) is {_NEITHER}"]),
    ("mapped", _all(_add, _map), []),
    ("missing-from-terraform", _map, [f"{_X} is in ducklake_function_zip_keys but declared in no ducklake*.tf"]),
    (
        "listed-as-prod",
        _all(_add, lambda t: _list_everywhere(t, _X)),
        ["prod Terraform function_names", f"{_X} (ducklake_new.tf) is"],
    ),
    ("prod-name-mapped", lambda t: _map(t, _DISP), [f"{_DISP} is in ducklake_function_zip_keys but"]),
    (
        "local-in-another-file",
        _all(
            lambda t: _put(t, _NEW_TF, _new("local.x")),
            lambda t: _put(t, _PERSONAL / "ducklake_names.tf", f'locals {{\n  x = "{_X}"\n}}\n'),
            _map,
        ),
        [],
    ),
    ("unresolved", lambda t: _put(t, _NEW_TF, _new("local.x")), ["ducklake Terraform function_name 'local.x' is unresolved"]),
    ("awaiting", _all(_add, _wait), []),
    (
        "awaiting-and-mapped",
        _all(
            _add,
            _wait,
            lambda t: _sub(
                t, _BL, "  ducklake_awaiting_wiring:", f"    {_X}: lambda-packages/x.zip\n  ducklake_awaiting_wiring:"
            ),
        ),
        ["so remove it from ducklake_awaiting_wiring"],
    ),
    ("awaiting-not-in-terraform", _wait, [f"{_X} is in ducklake_awaiting_wiring but declared in no ducklake*.tf"]),
    ("awaiting-prod-name", lambda t: _wait(t, _DISP), [f"{_DISP} is in ducklake_awaiting_wiring but"]),
    ("awaiting-no-date", _all(_add, lambda t: _wait(t, entry="{rec: rec-1}")), [_BAD_ENTRY]),
    ("awaiting-bad-date", _all(_add, lambda t: _wait(t, entry='{rec: rec-1, declared: "soon"}')), [_BAD_ENTRY]),
    ("awaiting-compact-date", _all(_add, lambda t: _wait(t, entry='{rec: rec-1, declared: "20261224"}')), [_BAD_ENTRY]),
    ("awaiting-week-date", _all(_add, lambda t: _wait(t, entry='{rec: rec-1, declared: "2026-W52-4"}')), [_BAD_ENTRY]),
    ("awaiting-impossible-date", _all(_add, lambda t: _wait(t, entry='{rec: rec-1, declared: "2026-02-30"}')), [_BAD_ENTRY]),
    ("awaiting-plain-date", _all(_add, lambda t: _wait(t, entry="{rec: rec-1, declared: 2026-12-24}")), []),
    ("awaiting-no-rec", _all(_add, lambda t: _wait(t, entry='{rec: later, declared: "2026-12-24"}')), [_BAD_ENTRY]),
    ("awaiting-extra-key", _all(_add, lambda t: _wait(t, entry='{rec: rec-1, declared: "2026-12-24", x: 1}')), [_BAD_ENTRY]),
    ("no-awaiting-key", lambda t: _sub(t, _BL, _NONE_WAIT, ""), [_BAD_SHAPE]),
    (
        "map-not-a-mapping",
        lambda t: _sub(t, _BL, "  ducklake_function_zip_keys:\n", "  ducklake_function_zip_keys: []\n  other:\n"),
        [_BAD_SHAPE],
    ),
    (
        "no-prod-function",
        _all(_add, lambda t: (t / _PROD_TF_PATH).unlink()),
        ["terraform/personal's prod files", f"{_X} (ducklake_new.tf) is"],
    ),
]


@pytest.mark.parametrize(("mutate", "expected"), [c[1:] for c in _DUCKLAKE_CASES], ids=[c[0] for c in _DUCKLAKE_CASES])
def test_ducklake_function_names_equal_contract(tmp_path: Path, mutate, expected: list[str]) -> None:
    """ducklake*.tf function names equal the deploy map plus the declared, not yet wired functions (rec-6907)."""
    _agreeing(tmp_path)
    mutate(tmp_path)
    failed = _run_check(tmp_path)
    assert len(failed) == len(expected), failed
    assert all(text in failure for text, failure in zip(expected, failed, strict=True)), failed


@pytest.mark.parametrize(
    ("in_terraform", "in_contract"),
    [([_DISP], [_DISP]), ([_X, _DISP], [_DISP]), ([_X, _DISP], [_X, _DISP]), ([_DISP], [_X, _DISP])],
    ids=["equal", "stray-in-terraform", "both-list-it", "missing-from-terraform"],
)
def test_prod_function_names_terraform_two_way(tmp_path: Path, in_terraform: list[str], in_contract: list[str]) -> None:
    """The prod Terraform function names equal prod_functions, in both directions (rec-6213)."""
    _agreeing(tmp_path)
    extra = _PROD_TF_DECOUPLED.replace(_DISP, _X).replace("scheduled_agent_dispatcher", "extra")
    _put(tmp_path, _PROD_TF_PATH, _PROD_TF_DECOUPLED + (extra if _X in in_terraform else ""))
    if _X in in_contract:
        _list_everywhere(tmp_path, _X)
    differ = f"prod Terraform function_names {sorted(in_terraform)} differ from prod_functions {sorted(in_contract)}."
    if _X not in in_contract:
        differ += f" {_X} is in {_PROD_TF_PATH.name}."
    expected = [] if in_terraform == in_contract else [f"Deploy-channel conformance: {differ}"]
    assert _run_check(tmp_path) == expected


@pytest.mark.parametrize("files", [[_PROD_TF_PATH], [_PERSONAL / "ducklake_lambdas.tf"]], ids=["prod", "ducklake"])
def test_empty_class_signal_survives_a_reworded_message(tmp_path: Path, monkeypatch, files: list[Path]) -> None:
    """An empty class is one failure, whatever that failure says (rec-7034)."""
    _agreeing(tmp_path)
    for path in files:
        (tmp_path / path).unlink()

    def reworded(failed: list[str], class_label: str = "ducklake") -> bool | None:
        own: list[str] = []
        state = _actual_decoupled_state(own, class_label)
        failed.extend("reworded" for _ in own)
        return state

    monkeypatch.setattr(f"{_actual_decoupled_state.__module__}._actual_decoupled_state", reworded)
    assert _run_check(tmp_path) == ["reworded"]


def test_a_mistyped_class_is_never_read_as_prod() -> None:
    """The state reader refuses a class label it does not know (rec-6961)."""
    with pytest.raises(ValueError, match="unknown Lambda class 'ducklak'"):
        _actual_decoupled_state([], "ducklak")


@pytest.mark.parametrize("label", ['"ducklake-ninth"', "ducklake_ninth", "ducklake-ninth"])
def test_a_function_with_a_hyphenated_or_unquoted_label_is_reported(tmp_path: Path, label: str) -> None:
    """An unlisted function is reported whatever Terraform label it carries (rec-7149)."""
    _agreeing(tmp_path)
    _put(tmp_path, _NEW_TF, _new().replace('"extra"', label))
    failed = _run_check(tmp_path)
    assert len(failed) == 1, failed
    assert f"{_X} (ducklake_new.tf) is {_NEITHER}" in failed[0]


@pytest.mark.parametrize("name", ["runtime_copies.tf", "scheduled_workflow_dispatch.tf", "ducklake_lambdas.tf"])
def test_copy_legs_fail_closed_on_unreadable_terraform(tmp_path: Path, monkeypatch, name: str) -> None:
    _agreeing(tmp_path)
    real = Path.read_text

    def read_text(self: Path, *args, **kwargs):
        if self.name == name:
            raise OSError("boom")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert any("cannot read" in f and name in f for f in _run_check(tmp_path))


def test_terraform_that_does_not_lex_is_reported(tmp_path: Path) -> None:
    _agreeing(tmp_path)
    _put(tmp_path, _NEW_TF, "locals {\n  x = <<EOT\nEOT\n}\n")
    assert any("cannot parse ducklake_new.tf:2 (heredoc)" in failure for failure in _run_check(tmp_path))


@pytest.mark.parametrize("rel", [_NEW_TF, Path("terraform") / "bootstrap" / "x.tf"], ids=["class-files", "runtime-leg"])
def test_terraform_that_is_not_utf8_is_reported(tmp_path: Path, rel: Path) -> None:
    """A Terraform file that is not UTF-8 is a failure that names it, never a crash (rec-7352)."""
    _agreeing(tmp_path)
    _put(tmp_path, rel, "")
    (tmp_path / rel).write_bytes(b"# \xff\n")
    failed = _run_check(tmp_path)
    assert failed
    assert all(f"cannot read {tmp_path / rel}: " in failure for failure in failed), failed


def test_a_class_of_nameless_blocks_is_still_compared(tmp_path: Path) -> None:
    """Blocks that all lack a function_name are an empty set of names, which is compared, not skipped (rec-7365)."""
    _agreeing(tmp_path)
    for rel in (_PROD_TF_PATH, _PERSONAL / "ducklake_lambdas.tf"):
        _put(tmp_path, rel, _DISPATCHER_TF_DECOUPLED)
    failed = _run_check(tmp_path)
    assert len(failed) == 3, failed
    assert f"prod Terraform function_names [] differ from prod_functions {[_DISP]}." in failed[0]
    assert all("in ducklake_function_zip_keys but declared in no ducklake*.tf" in failure for failure in failed[1:])


@pytest.mark.parametrize("rel", [_BL, _BL.with_name("environment-taxonomy.yaml"), _MANIFEST_PATH], ids=lambda rel: rel.stem)
def test_impossible_contract_date_is_reported_as_a_failure(tmp_path: Path, rel: Path) -> None:
    """YAML raises a bare ValueError for 2026-13-01; the check names the file instead of crashing (rec-7053)."""
    _agreeing(tmp_path)
    _put(tmp_path, rel, (tmp_path / rel).read_text(encoding="utf-8") + "reviewed: 2026-13-01\n")
    failed = _run_check(tmp_path)
    assert failed
    assert all(f"cannot read/parse {tmp_path / rel}: month must be in 1..12" in f for f in failed), failed
