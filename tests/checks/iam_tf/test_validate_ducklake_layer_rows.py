"""DuckLake layer publishing (rec-4253): a new version sits beside the live one, and each function states its engine."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.iam_tf import validate_ducklake_layer_rows as layer_rows
from scripts.checks.iam_tf.validate_ducklake_layer_rows import (
    edited_row_problems,
    layer_row_problems,
    validate_ducklake_layer_rows,
)
from tests.fixtures.terraform_hcl_blocks import _TERRAFORM_PERSONAL_DIR, tf_dir_file_texts


def _real_texts() -> dict[str, str]:
    return tf_dir_file_texts(_TERRAFORM_PERSONAL_DIR)


_KEYS = {
    "deps": "lambda-packages/ducklake-deps-1-5-4-aaaaaaaa-layer.zip",
    "extensions": "lambda-packages/ducklake-extensions-1-5-4-bbbbbbbb-layer.zip",
}


def _row(name: str, key: str) -> str:
    engine = ".".join(key.split("-")[3:6])
    return (
        f'resource "aws_lambda_layer_version" "{name}" {{\n  description = "engine {engine}"\n  s3_key      = "{key}"\n\n'
        "  lifecycle {\n    prevent_destroy = true\n    ignore_changes  = [source_code_hash]\n  }\n}\n"
    )


def _tree(engine: str = "1.5.4", deps: str = "ducklake_deps", extensions: str = "ducklake_extensions", extra: str = "") -> str:
    return (
        f'locals {{\n  ducklake_engine_version       = "{engine}"\n'
        f"  ducklake_deps_layer_arn       = aws_lambda_layer_version.{deps}.arn\n"
        f"  ducklake_extensions_layer_arn = aws_lambda_layer_version.{extensions}.arn\n}}\n"
        + _row("ducklake_deps", _KEYS["deps"])
        + _row("ducklake_extensions", _KEYS["extensions"])
        + extra
        + 'resource "aws_lambda_function" "ducklake_f" {\n  layers = [\n    local.ducklake_deps_layer_arn,\n  ]\n\n'
        "  environment {\n    variables = {\n      DUCKLAKE_ENGINE_VERSION = local.ducklake_engine_version\n    }\n  }\n}\n"
    )


def _problems(text: str, *, wanted=_KEYS, pinned: str = "1.5.4", verified=("1.5.4", "2.0.2")) -> list[str]:
    return layer_row_problems({"a.tf": text}, wanted_keys=dict(wanted), pinned=pinned, verified=list(verified))


_NEW = {k: v.replace("1-5-4", "2-0-2") for k, v in _KEYS.items()}
_NEW_ROWS = _row("ducklake_deps_2_0_2", _NEW["deps"]) + _row("ducklake_extensions_2_0_2", _NEW["extensions"])


def test_layer_republish_never_destroys_a_live_version() -> None:
    assert _problems(_tree()) == []
    assert any("prevent_destroy" in p for p in _problems(_tree().replace("prevent_destroy = true", "prevent_destroy = false")))
    assert any("literal" in p for p in _problems(_tree().replace('"engine 1.5.4"', '"engine ${local.x}"')))
    assert any("does not name engine 1.5.4" in p for p in _problems(_tree().replace('"engine 1.5.4"', '"engine 1.5.3"')))
    unmarked = _tree().replace("ignore_changes  = [source_code_hash]", "ignore_changes  = []")
    assert any("marker" in p for p in _problems(unmarked))
    assert any(
        "neither an engine layer's" in p
        for p in _problems(_tree(extra=_row("other", "lambda-packages/ducklake-new-a-b-c.zip")))
    )
    shared = _tree(extra=_row("copy", _KEYS["deps"]))
    assert any("shares s3_key" in p for p in _problems(shared))
    bumped = {**_KEYS, "deps": _KEYS["deps"].replace("aaaaaaaa", "cccccccc")}
    assert [p for p in _problems(_tree(), wanted=bumped) if "no layer row" in p and bumped["deps"] in p]


@pytest.mark.parametrize(
    "old, new",
    [
        ('"engine 1.5.4"', '"engine 1.5.40"'),
        ('"engine 1.5.4"', '"engine 11.5.4"'),
        ('"engine 1.5.4"', "var.description"),
        ("    prevent_destroy = true", "    /*\n    prevent_destroy = true\n    */"),
    ],
)
def test_a_lookalike_row_is_refused(old: str, new: str) -> None:
    assert old in _tree()
    assert _problems(_tree().replace(old, new)) != []


@pytest.mark.parametrize(
    "old, new",
    [
        ("prevent_destroy = true", "prevent_destroy = true # keep"),
        ('= "1.5.4"', '= "1.5.4" // live'),
        ("[source_code_hash]", "[\n      source_code_hash,\n    ]"),
        ("DUCKLAKE_ENGINE_VERSION =", '"DUCKLAKE_ENGINE_VERSION" ='),
        ('"ducklake_f"', '"ducklake-f"'),
        ("locals {", '/*\nresource "aws_lambda_layer_version" "old" {\n}\n*/\nlocals {\n  arn = "a/*"'),
    ],
)
def test_the_same_tree_written_another_way_passes(old: str, new: str) -> None:
    assert old in _tree()
    assert _problems(_tree().replace(old, new)) == []


def test_a_published_row_is_never_edited_only_added_or_removed() -> None:
    base = {"a.tf": _tree()}
    rekeyed = {"a.tf": _tree().replace("aaaaaaaa", "cccccccc")}
    assert [p for p in edited_row_problems(base, rekeyed) if "ducklake_deps " in p]
    assert edited_row_problems(base, {"a.tf": "# a comment\n" + _tree(extra=_NEW_ROWS)}) == []
    assert edited_row_problems(base, {"a.tf": _tree().replace(_row("ducklake_deps", _KEYS["deps"]), "")}) == []
    unprotected = {"a.tf": _tree().replace("prevent_destroy = true", "prevent_destroy = false")}
    assert edited_row_problems(unprotected, base) == []


def test_the_check_compares_the_tree_with_its_diff_base(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = re.findall(r'resource "aws_lambda_layer_version" "(\w+)"', "".join(_real_texts().values()))
    planted = {"planted.tf": _row(rows[0], _KEYS["deps"])}
    with monkeypatch.context() as patched:
        patched.setattr(layer_rows, "_base_texts", lambda names: planted)
        failed: list[str] = []
        validate_ducklake_layer_rows(failed)
        assert [p for p in failed if f"layer row {rows[0]} is published and was edited" in p]
    monkeypatch.setattr(_common, "status_diff_base", lambda: None)
    failed = []
    validate_ducklake_layer_rows(failed)
    assert len(failed) == 1 and "no diff base" in failed[0]


def test_an_engine_switch_and_its_rollback_change_only_the_selection() -> None:
    switched = _tree("2.0.2", "ducklake_deps_2_0_2", "ducklake_extensions_2_0_2", _NEW_ROWS)
    assert _problems(switched, wanted=_NEW, pinned="2.0.2") == []
    assert _problems(_tree(extra=_NEW_ROWS), wanted=_NEW, pinned="2.0.2") == []
    assert _problems(switched, wanted=_NEW, pinned="2.0.2", verified=("1.5.4",)) != []
    mixed = _tree("2.0.2", "ducklake_deps_2_0_2", "ducklake_extensions", _NEW_ROWS)
    assert any("extensions" in p for p in _problems(mixed, wanted=_NEW, pinned="2.0.2"))


def test_a_function_with_an_engine_layer_states_its_engine() -> None:
    silent = _tree().replace("DUCKLAKE_ENGINE_VERSION = local.ducklake_engine_version", 'OTHER = "x"')
    assert [p for p in _problems(silent) if "does not set" in p]
    for stated in ('"1.5.4"', '""', "var.engine"):
        wrong = _tree().replace("= local.ducklake_engine_version", f"= {stated}")
        assert [p for p in _problems(wrong) if "does not set" in p], stated
    listed = "  layers = [\n    local.ducklake_deps_layer_arn,\n  ]\n"
    for empty in ("  layers = []\n", ""):
        assert [p for p in _problems(_tree().replace(listed, empty)) if "no engine layer" in p], empty
    for layer in ("aws_lambda_layer_version.ducklake_deps.arn", "var.ducklake_layer", '"arn:planted"'):
        direct = _tree().replace("    local.ducklake_deps_layer_arn,", f"    {layer},")
        assert [p for p in _problems(direct) if "takes layers" in p], layer


def test_every_deployed_function_uses_the_shared_selection() -> None:
    contract = yaml.safe_load((_common.ROOT / "docs/contracts/build-lambda.yaml").read_text(encoding="utf-8"))
    deployed = contract["deploy_targets"]["ducklake_function_zip_keys"]
    functions = layer_rows._blocks(_real_texts())[2]
    names = {name.removeprefix("agent-platform-").replace("-", "_") for name in deployed}
    assert names and names <= functions.keys()
    assert [name for name in names if "local.ducklake_deps_layer_arn," not in functions[name]] == []
    reads = yaml.safe_load((_common.ROOT / "docs/contracts/environment-reads.yaml").read_text(encoding="utf-8"))
    assert reads["deploy_output"]["DUCKLAKE_ENGINE_VERSION"] == "terraform/personal/ducklake_lambdas.tf"
    failed: list[str] = []
    validate_ducklake_layer_rows(failed)
    assert failed == []


def test_an_unreadable_tree_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for broken in (_tree().replace("  }\n}\n", "  }\n  }\n"), _tree() + '  resource "aws_lambda_function" "g" {\n  }\n'):
        assert [p for p in _problems(broken) if "could not be read" in p]
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    version = tmp_path / "config/lambda/ducklake/version.yaml"
    for content in (
        None,
        "duckdb_version: [",
        'duckdb_version: "1.5.4"\n',
        'duckdb_version: "1.5.4"\nverified_engine_versions: "1.5.4"\n',
    ):
        if content is not None:
            version.parent.mkdir(parents=True, exist_ok=True)
            version.write_text(content, encoding="utf-8")
        failed: list[str] = []
        validate_ducklake_layer_rows(failed)
        assert len(failed) == 1 and "could not be read" in failed[0], content
