"""github_ci_pr's S3 grants for the pull request DuckLake artifact build (rec-6598, Decision 143 cl.1).

The role reads the build's vendored inputs and writes only the object names the build writes under lambda-packages/pr/.
The write patterns are checked against the keys scripts.ci.ducklake_artifacts.upload_only really writes, so a new
DuckLake artifact outside the pattern goes red here, not on a pull request's upload.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from scripts import build_lambda_config
from scripts.checks.iam_tf import validate_ci_branch_state_fence as _fence
from scripts.checks.iam_tf import validate_convergence_writer_isolation as _cwi
from scripts.checks.iam_tf import validate_invoke_implies_resolve as _vir
from scripts.ci import ducklake_artifacts
from tests.fixtures.ducklake_artifact_fakes import _FakeS3Client, _write_packages
from tests.fixtures.terraform_hcl_blocks import _TERRAFORM_PERSONAL_DIR

_BUCKET = "${aws_s3_bucket.data_lake.arn}"
_SHA = "0" * 40
_READ_PREFIXES = ("convergence/personal/", "tf-provider-mirror/", "ducklake-pgclient/", "ducklake-extensions/")
_WRITE_PREFIX = "lambda-packages/pr/"
_BUCKET_ACTIONS = {"s3:ListBucket", "s3:GetBucketLocation"}
_COMMENT_LINE_RE = re.compile(r"^[ \t]*(?:#|//).*$", re.MULTILINE)


def _s3_allows(text: str) -> list[tuple[str, list[str]]]:
    """(action, object key patterns) for every S3 object action the role is allowed; ValueError on an unparsed grant."""
    text = _COMMENT_LINE_RE.sub("", text)
    docs = _cwi._parse_full_policy_documents(text)
    doc_name = _vir._parse_role_policy_map(text)["github_ci_pr"]
    block = next(m for m in _vir._DATA_BLOCK_RE.finditer(text) if m.group("name") == doc_name)
    if _fence._UNPARSED_RE.search(_vir._extract_block(text, block.end() - 1)):
        raise ValueError(f"{doc_name} uses a construct the parsers cannot read")
    unresolved: list[str] = []
    allows: list[tuple[str, list[str]]] = []
    for stmt in _vir._resolve_statements(doc_name, docs, unresolved=unresolved):
        if stmt["effect"] != "Allow":
            continue
        if not stmt["actions"]:
            raise ValueError(f"statement {stmt['sid']} has no parsed actions")
        for action in stmt["actions"]:
            if not action.startswith(("s3:", "*")) or action in _BUCKET_ACTIONS:
                continue
            resources = _vir._QUOTED_RE.findall(stmt["resources_raw"])
            if not resources or not all(r.startswith(f"{_BUCKET}/") for r in resources):
                raise ValueError(f"statement {stmt['sid']} has an S3 resource outside the data-lake bucket's objects")
            allows.append((action, [r.removeprefix(f"{_BUCKET}/") for r in resources]))
    if unresolved:
        raise ValueError(f"unresolved policy documents {unresolved}")
    return allows


def grant_problems(text: str) -> list[str]:
    """Every S3 object grant outside: GetObject under the four read prefixes, PutObject under lambda-packages/pr/."""
    problems = []
    for action, patterns in _s3_allows(text):
        allowed = {"s3:GetObject": _READ_PREFIXES, "s3:PutObject": (_WRITE_PREFIX,)}.get(action, ())
        problems += [f"{action} on {p}" for p in patterns if not allowed or not p.startswith(allowed)]
    return problems


def _patterns(text: str, action: str) -> list[str]:
    return [p for a, patterns in _s3_allows(text) if a == action for p in patterns]


def _granted(key: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(key, p) for p in patterns)


def _real_text() -> str:
    return _vir._read_root_text(_TERRAFORM_PERSONAL_DIR)


def _build_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> set[str]:
    """Every key the upload-only build writes, with the build contract's zips on disk."""
    zips = {key.rsplit("/", 1)[-1] for key in build_lambda_config._build_ducklake_function_zip_keys().values()}
    zips |= {f"{name}.zip" for name in build_lambda_config._build_ducklake_layer_names()}
    monkeypatch.setattr(ducklake_artifacts, "build_ducklake_only", lambda: None)
    monkeypatch.setattr(ducklake_artifacts, "record_inputs", lambda *_a, **_kw: {})
    client = _FakeS3Client()
    packages = _write_packages(tmp_path, sorted(zips))
    ducklake_artifacts.upload_only(_SHA, "bucket", packages_dir=packages, s3_client=client)
    return set(client.objects)


def test_pr_role_writes_only_the_lambda_packages_prefix() -> None:
    text = _real_text()
    assert grant_problems(text) == []
    assert _patterns(text, "s3:PutObject"), "the role has no artifact upload grant"


def test_pr_role_may_write_every_key_the_artifact_build_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keys = _build_keys(monkeypatch, tmp_path)
    patterns = _patterns(_real_text(), "s3:PutObject")
    assert len(keys) >= 11
    assert sorted(k for k in keys if not _granted(k, patterns)) == []


@pytest.mark.parametrize(
    "key",
    [
        "lambda-packages/data-pipeline.zip",
        "lambda-packages/ducklake-writer.zip",
        f"lambda-packages/{_SHA}/ducklake-writer.zip",
        f"lambda-packages/{_SHA}/inputs.json",
        f"lambda-packages/{_SHA}/superseded-by.json",
        f"lambda-packages/pr/{_SHA}/superseded-by.json",
    ],
)
def test_pr_role_may_not_write_keys_the_artifact_build_never_writes(key: str) -> None:
    patterns = _patterns(_real_text(), "s3:PutObject")
    assert patterns and not _granted(key, patterns)


def test_pr_role_reads_the_vendored_build_inputs() -> None:
    patterns = _patterns(_real_text(), "s3:GetObject")
    keys = (f"{build_lambda_config.DUCKLAKE_EXT_S3_PREFIX}/x", f"{build_lambda_config.DUCKLAKE_PGCLIENT_S3_PREFIX}/pg_dump16")
    assert [k for k in keys if not _granted(k, patterns)] == []


def _hcl(actions: str, resource: str) -> str:
    return (
        'data "aws_iam_policy_document" "github_ci_pr" {\n  statement {\n    sid       = "X"\n    effect    = "Allow"\n'
        f'    actions   = [{actions}]\n    resources = ["{resource}"]\n  }}\n}}\n'
        'resource "aws_iam_role_policy" "github_ci_pr" {\n  policy = data.aws_iam_policy_document.github_ci_pr.json\n}\n'
    )


@pytest.mark.parametrize(
    ("actions", "resource"),
    [
        ('"s3:PutObject"', f"{_BUCKET}/*"),
        ('"s3:PutObject"', f"{_BUCKET}/convergence/personal/*"),
        ('"s3:PutObject", "s3:DeleteObject"', f"{_BUCKET}/lambda-packages/pr/*"),
        ('"s3:PutObject"', f"{_BUCKET}/lambda-packages/*"),
        ('"s3:*"', f"{_BUCKET}/lambda-packages/pr/*"),
        ('"s3:GetObject"', f"{_BUCKET}/tfstate/personal/*"),
    ],
)
def test_a_wider_grant_is_red(actions: str, resource: str) -> None:
    assert grant_problems(_hcl(actions, resource)) != []


@pytest.mark.parametrize(("old", "new"), [(f"{_BUCKET}/", "arn:aws:s3:::other/"), ("resources", "not_resources")])
def test_an_unparsed_resource_raises(old: str, new: str) -> None:
    text = _hcl('"s3:PutObject"', f"{_BUCKET}/lambda-packages/pr/*")
    assert grant_problems(text) == []
    with pytest.raises(ValueError):
        grant_problems(text.replace(old, new))
