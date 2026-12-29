"""The prod class is every terraform/personal/*.tf outside ducklake*.tf: a stray function in any of them fails (rec-6213)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.ops_governance.validate_deploy_channel_conformance import (
    _class_tf_paths,
    validate_deploy_channel_conformance,
)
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
    "  prod_awaiting_wiring: {}\n"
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
_STRAY_TF = _stray('"agent-platform-stray"')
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
        (
            {"ducklake_a.tf": _STRAY_TF, "ducklake_b.tf": _STRAY_TF.replace('"stray"', '"twin"')},
            ["is declared in Terraform but in neither ducklake_function_zip_keys nor ducklake_awaiting_wiring."],
        ),
    ],
    ids=["coupled", "literal", "local-in-another-file", "unresolved", "ducklake-file-is-not-prod", "one-name-in-two-files"],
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


def test_absent_ducklake_file_leaves_the_prod_class_compared(fixture_project: Path) -> None:
    """An empty ducklake class hides neither the prod coupling nor the prod names (rec-7033)."""
    root = _tree(fixture_project)
    (root / "terraform/personal/ducklake_lambdas.tf").unlink()
    (root / "terraform/personal/new.tf").write_text(_STRAY_TF, encoding="utf-8")
    taxonomy = _TAXONOMY.replace("prod_class: DECOUPLED", "prod_class: COUPLED")
    (root / "docs/contracts/environment-taxonomy.yaml").write_text(taxonomy, encoding="utf-8")
    expected = ["terraform/personal's ducklake files", "conformance.prod_class claims COUPLED", _DIFFER]
    failed = _run(root)
    assert len(failed) == len(expected), failed
    assert all(text in failure for text, failure in zip(expected, failed, strict=True)), failed


_ATTRIBUTE_TF = 'resource "aws_sns_topic" "t" {{\n  stray = "{}"\n}}\n'


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"a.tf": _NAMES_TF, "b.tf": _ATTRIBUTE_TF.format("other")}, _DIFFER),
        ({"b.tf": _ATTRIBUTE_TF.format(_DISP)}, "'local.stray' is unresolved or ambiguous"),
        ({"a.tf": 'locals {\n  tags = {\n    stray = "x"\n  }\n}\n'}, "'local.stray' is unresolved or ambiguous"),
        ({"a.tf": 'locals {\n  stray = "agent-platform-${var.x}"\n}\n'}, "'local.stray' is unresolved or ambiguous"),
    ],
    ids=["not-made-ambiguous", "not-satisfied", "not-from-inside-a-local", "not-a-plain-string"],
)
def test_local_name_resolves_only_from_locals_blocks(fixture_project: Path, files: dict[str, str], expected: str) -> None:
    """local.X is a locals entry, never an attribute that happens to be called X (rec-6949)."""
    root = _tree(fixture_project)
    for name, text in {"new.tf": _stray("local.stray"), **files}.items():
        (root / "terraform" / "personal" / name).write_text(text, encoding="utf-8")
    failed = _run(root)
    assert len(failed) == 1, failed
    assert expected in failed[0]


def test_commented_out_function_block_is_ignored(fixture_project: Path) -> None:
    """A commented-out function is neither counted as coupled nor compared by name (rec-6950)."""
    root = _tree(fixture_project)
    commented = "".join(f"# {line}\n" for line in _COUPLED_STRAY_TF.splitlines())
    (root / "terraform" / "personal" / "new.tf").write_text(commented, encoding="utf-8")
    assert _run(root) == []


def test_file_that_does_not_lex_is_reported(fixture_project: Path) -> None:
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / "new.tf").write_text("locals {\n  x = <<EOT\nEOT\n}\n", encoding="utf-8")
    failed = _run(root)
    assert failed
    assert all("cannot parse new.tf:2 (heredoc)" in failure for failure in failed), failed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (_COUPLED_STRAY_TF, ["Without it: stray (new.tf).", "agent-platform-stray is in new.tf."]),
        (_stray("each.value"), ["'each.value' is unresolved or ambiguous (new.tf, resource stray)."]),
    ],
    ids=["coupled-and-unlisted", "unresolved"],
)
def test_failure_names_the_offending_file(fixture_project: Path, text: str, expected: list[str]) -> None:
    """Each failure about a function says which file, and which resource or function, to look at (rec-6951)."""
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / "new.tf").write_text(text, encoding="utf-8")
    failed = _run(root)
    assert len(failed) == len(expected), failed
    assert all(failure.endswith(text) for text, failure in zip(expected, failed, strict=True)), failed


def test_unknown_class_label_is_refused(fixture_project: Path) -> None:
    """A mistyped class label never reads as the prod class (rec-6961)."""
    with pytest.raises(ValueError, match="unknown Lambda class 'ducklak'"):
        _class_tf_paths("ducklak")


@pytest.mark.parametrize("value", [None, ["a"], "text", 5], ids=["null", "list", "text", "number"])
@pytest.mark.parametrize(
    ("name", "key", "expected"),
    [
        ("docs/contracts/build-lambda.yaml", "deploy_channels", "missing deploy_channels.ducklake_functions.channel_class"),
        ("docs/contracts/build-lambda.yaml", "deploy_targets", "deploy_targets.prod_functions is not a non-empty list"),
        ("docs/contracts/environment-taxonomy.yaml", "conformance", "missing conformance.prod_class"),
        ("src/lambdas/data-pipeline/manifest.yaml", "functions", "manifest.yaml functions"),
    ],
    ids=["deploy_channels", "deploy_targets", "conformance", "functions"],
)
def test_section_of_the_wrong_kind_is_reported(
    fixture_project: Path, name: str, key: str, expected: str, value: object
) -> None:
    """A section that is empty or of another kind is a failure that names it, never a crash (rec-7053)."""
    path = _tree(fixture_project) / name
    data = yaml.safe_load(path.read_text(encoding="utf-8")) | {key: value}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert any(expected in failure for failure in _run(fixture_project))


@pytest.mark.parametrize("value", [None, ["a"]], ids=["null", "list"])
@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("ducklake_functions", "missing deploy_channels.ducklake_functions.channel_class"),
        ("prod_functions", "deploy_channels.prod_functions missing governed_channel and/or break_glass_only"),
    ],
)
def test_nested_section_of_the_wrong_kind_is_reported(fixture_project: Path, key: str, expected: str, value: object) -> None:
    """A deploy_channels entry that is empty or a list is one failure that names it, never a crash (rec-7379)."""
    path = _tree(fixture_project) / "docs/contracts/build-lambda.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["deploy_channels"][key] = value
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    failed = _run(fixture_project)
    assert len(failed) == 1, failed
    assert expected in failed[0]


_BAD_SHAPE = "needs a non-empty ducklake_function_zip_keys mapping and a ducklake_awaiting_wiring mapping"
_BAD_ENTRY = "ducklake_awaiting_wiring x must hold exactly rec"


@pytest.mark.parametrize(
    ("targets", "expected"),
    [
        ({"ducklake_function_zip_keys": {}}, _BAD_SHAPE),
        ({"ducklake_function_zip_keys": ["agent-platform-ducklake-writer"]}, _BAD_SHAPE),
        ({"ducklake_awaiting_wiring": ["a"]}, _BAD_SHAPE),
        ({"ducklake_awaiting_wiring": {"x": None}}, _BAD_ENTRY),
        ({"ducklake_awaiting_wiring": {"x": ["rec", "declared"]}}, _BAD_ENTRY),
    ],
    ids=["empty-map", "map-is-a-list", "awaiting-is-a-list", "entry-is-null", "entry-is-a-list"],
)
def test_ducklake_target_of_the_wrong_shape_is_reported(fixture_project: Path, targets: dict, expected: str) -> None:
    """A deploy_targets map or awaiting entry of the wrong shape is a failure that names it, never a crash (rec-7033)."""
    path = _tree(fixture_project) / "docs/contracts/build-lambda.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["deploy_targets"] |= targets
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert expected in _run(fixture_project)[0]


def test_manifest_that_is_no_mapping_is_reported(fixture_project: Path) -> None:
    """A manifest whose top level is a list is a failure, never a crash (rec-7053)."""
    path = _tree(fixture_project) / "src/lambdas/data-pipeline/manifest.yaml"
    path.write_text("- a\n", encoding="utf-8")
    assert any("manifest.yaml functions" in failure for failure in _run(fixture_project))


_STRAY = "agent-platform-stray"
_WAITS = {"rec": "rec-1", "declared": "2026-12-27"}
_BAD_PROD_ENTRY = f"prod_awaiting_wiring {_STRAY} (new.tf) must hold exactly rec"
_NOT_IN_PROD_TF = "is in prod_awaiting_wiring but declared in no terraform/personal file outside ducklake*.tf."


@pytest.mark.parametrize(
    ("file_name", "targets", "expected"),
    [
        ("new.tf", {"prod_awaiting_wiring": {_STRAY: _WAITS}}, []),
        ("new.tf", {"prod_awaiting_wiring": {}}, [_DIFFER]),
        ("new.tf", {"prod_awaiting_wiring": {_STRAY: {"rec": "rec-1"}}}, [_BAD_PROD_ENTRY]),
        ("new.tf", {"prod_awaiting_wiring": {_STRAY: _WAITS | {"declared": "soon"}}}, [_BAD_PROD_ENTRY]),
        ("new.tf", {"prod_awaiting_wiring": {_STRAY: _WAITS | {"rec": "later"}}}, [_BAD_PROD_ENTRY]),
        ("new.tf", {"prod_awaiting_wiring": {_STRAY: _WAITS, "x": _WAITS}}, [f"prod function x {_NOT_IN_PROD_TF}"]),
        (
            "ducklake_new.tf",
            {"prod_awaiting_wiring": {_STRAY: _WAITS}},
            [f"prod function {_STRAY} {_NOT_IN_PROD_TF}", f"ducklake function {_STRAY} (ducklake_new.tf) is declared"],
        ),
        (
            "new.tf",
            {"prod_awaiting_wiring": {_STRAY: _WAITS, _DISP: _WAITS}},
            [f"{_DISP} (scheduled_workflow_dispatch.tf) is"],
        ),
        ("new.tf", {"ducklake_awaiting_wiring": {_STRAY: _WAITS}}, [_DIFFER, f"{_STRAY} is in ducklake_awaiting_wiring but"]),
        ("new.tf", {"prod_awaiting_wiring": None}, ["prod_awaiting_wiring is not a mapping"]),
        ("new.tf", {"prod_awaiting_wiring": [_STRAY]}, ["prod_awaiting_wiring is not a mapping"]),
    ],
    ids=[
        "declared",
        "undeclared",
        "no-date",
        "bad-date",
        "bad-rec",
        "not-in-terraform",
        "in-a-ducklake-file",
        "already-listed",
        "in-the-other-list",
        "null",
        "a-list",
    ],
)
def test_prod_function_awaiting_its_apply_must_be_declared(
    fixture_project: Path, file_name: str, targets: dict, expected: list[str]
) -> None:
    """Terraform may add a prod function first, if prod_awaiting_wiring names it with a rec and a date (rec-6963)."""
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / file_name).write_text(_STRAY_TF, encoding="utf-8")
    path = root / "docs/contracts/build-lambda.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["deploy_targets"] |= targets
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    failed = _run(root)
    assert len(failed) == len(expected), failed
    assert all(text in failure for text, failure in zip(expected, failed, strict=True)), failed


@pytest.mark.parametrize(
    ("name", "old", "new", "expected"),
    [
        (
            "src/lambdas/data-pipeline/manifest.yaml",
            f"  - {_DISP}\n",
            f"  - {_DISP}\n  - {_STRAY}\n",
            "manifest.yaml functions",
        ),
        (".github/workflows/deploy-prod-lambdas.yml", f"S {_DISP}", f"S {_DISP} {_STRAY}", "freshness names"),
        (
            ".github/workflows/deploy-prod-lambdas.yml",
            f"--function-name {_DISP}",
            f"--function-name {_STRAY}",
            "--function-name",
        ),
    ],
    ids=["manifest", "freshness", "function-name"],
)
def test_awaiting_prod_function_is_not_deployed(fixture_project: Path, name: str, old: str, new: str, expected: str) -> None:
    """The manifest and the deploy workflow never name a function that awaits its wiring (rec-6963)."""
    root = _tree(fixture_project)
    (root / "terraform" / "personal" / "new.tf").write_text(_STRAY_TF, encoding="utf-8")
    contract, copy = root / "docs/contracts/build-lambda.yaml", root / name
    entry = f'  prod_awaiting_wiring:\n    {_STRAY}: {{rec: rec-1, declared: "2026-12-27"}}\n'
    contract.write_text(_BUILD_LAMBDA.replace("  prod_awaiting_wiring: {}\n", entry), encoding="utf-8")
    copy.write_text(copy.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    failed = _run(root)
    assert len(failed) == 1, failed
    assert expected in failed[0]
