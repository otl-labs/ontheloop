"""Terraform names Lambda packages only at keys that main's jobs write (rec-6662).

A pull request's build uploads under lambda-packages/pr/ alone. Every other key under lambda-packages/ (the fixed
keys Terraform's s3_key names, and the per-commit keys fetch_reviewed copies from) has main's jobs as its only writer.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase

import pytest
import yaml

from scripts.checks.iam_tf import validate_convergence_writer_isolation as _cwi
from scripts.checks.iam_tf import validate_invoke_implies_resolve as _vir
from scripts.ci.ducklake_artifacts import DUCKLAKE_ARTIFACT_NAMES
from tests.fixtures.terraform_hcl_blocks import _TERRAFORM_PERSONAL_DIR

_SHA = "0" * 40
_S3_KEY_RE = re.compile(r"^\s*s3_key\s*=\s*(.+?)\s*$", re.MULTILINE)
_MAIN_KEY_RE = re.compile(r'"lambda-packages/([a-z0-9-]+\.zip)"')
_COMMENT_LINE_RE = re.compile(r"^[ \t]*(?:#|//).*$", re.MULTILINE)
_BUCKET = "${aws_s3_bucket.data_lake.arn}/"
_MAIN_ONLY_ROLES = {"github_ci_deploy"}


def _text() -> str:
    return _COMMENT_LINE_RE.sub("", _vir._read_root_text(_TERRAFORM_PERSONAL_DIR))


def misplaced_keys(text: str) -> list[str]:
    return [value for value in _S3_KEY_RE.findall(text) if not _MAIN_KEY_RE.fullmatch(value)]


def package_writers(text: str, keys: list[str]) -> set[str]:
    """Every CI role with an Allow that can write one of *keys*; ValueError on a policy that cannot be resolved."""
    docs = _cwi._parse_full_policy_documents(text)
    writers = set()
    for role, doc_name in _vir._parse_role_policy_map(text).items():
        unresolved: list[str] = []
        for stmt in _vir._resolve_statements(doc_name, docs, unresolved=unresolved):
            if stmt["effect"] != "Allow" or not any(fnmatchcase("s3:PutObject", a) for a in stmt["actions"]):
                continue
            patterns = [r.removeprefix(_BUCKET) for r in _vir._QUOTED_RE.findall(stmt["resources_raw"])]
            if any(fnmatchcase(key, p) for key in keys for p in patterns):
                writers.add(role)
        if unresolved:
            raise ValueError(f"{role}: unresolved policy documents {unresolved}")
    return writers


def _main_keys(text: str) -> list[str]:
    named = [m.group(0).strip('"') for m in _MAIN_KEY_RE.finditer(text)]
    per_commit = [f"lambda-packages/{_SHA}/{n}" for n in (*DUCKLAKE_ARTIFACT_NAMES, "inputs.json", "superseded-by.json")]
    return named + per_commit


def test_terraform_names_only_the_main_build_prefix() -> None:
    text = _text()
    assert len(_S3_KEY_RE.findall(text)) >= 12
    assert misplaced_keys(text) == []
    assert package_writers(text, _main_keys(text)) == _MAIN_ONLY_ROLES


def test_the_push_job_uploads_every_ducklake_package_the_build_makes() -> None:
    contract = yaml.safe_load((_TERRAFORM_PERSONAL_DIR.parents[1] / "docs/contracts/build-lambda.yaml").read_text())
    assert set(DUCKLAKE_ARTIFACT_NAMES) == set(contract["pipelines"]["ducklake"]["artifacts"])


@pytest.mark.parametrize("value", ['"lambda-packages/pr/x/ducklake-writer.zip"', '"other/ducklake-writer.zip"', "var.key"])
def test_a_key_outside_the_main_prefix_is_named(value: str) -> None:
    assert misplaced_keys(f"resource {{\n  s3_key = {value}\n}}\n") == [value]


@pytest.mark.parametrize("pattern", ["lambda-packages/*", "lambda-packages/*/ducklake-*.zip", "*"])
def test_a_role_that_can_write_a_main_key_is_named(pattern: str) -> None:
    text = (
        'data "aws_iam_policy_document" "x" {\n  statement {\n    effect    = "Allow"\n    actions   = ["s3:PutObject"]\n'
        f'    resources = ["{_BUCKET}{pattern}"]\n  }}\n}}\n'
        'resource "aws_iam_role_policy" "x" {\n  policy = data.aws_iam_policy_document.x.json\n}\n'
    )
    keys = ["lambda-packages/ducklake-writer.zip", f"lambda-packages/{_SHA}/ducklake-writer.zip"]
    assert package_writers(text, keys) == {"x"}
