"""The build package prefix expires overwritten copies only (rec-4729).

Reads the real terraform/personal tree: the data-lake lifecycle configuration has exactly one rule for the build package
prefix, and it removes noncurrent versions after 30 days and nothing else. Each predicate has a red case on changed text.
"""

from __future__ import annotations

import re

import pytest

from tests.fixtures.terraform_hcl_blocks import (
    _TERRAFORM_PERSONAL_DIR,
    find_resource_block,
    split_rule_blocks,
    tf_dir_file_texts,
)

_LOCAL = "lambda_packages_data_prefix"
_PREFIX = "lambda-packages"
_RULE_ID = "lambda-packages-noncurrent-reclaim"
_DAYS = 30
_BLOCKS = {
    "filter": f'prefix = "$<local.{_LOCAL}>/"',
    "noncurrent_version_expiration": f"noncurrent_days = {_DAYS}",
    "expiration": "expired_object_delete_marker = true",
    "abort_incomplete_multipart_upload": "days_after_initiation = 1",
}
_S3_KEY_RE = re.compile(r"\bs3_key\s*=\s*([^\n]*)")
_STRING_OR_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\\n])*")|/\*.*?\*/|(?:#|//)[^\n]*', re.DOTALL)


def _lifecycle_block(file_texts: dict[str, str]) -> str:
    blocks = [
        find_resource_block(text, "aws_s3_bucket_lifecycle_configuration", "data_lake")
        for text in file_texts.values()
        if 'resource "aws_s3_bucket_lifecycle_configuration" "data_lake"' in text
    ]
    assert len(blocks) == 1, f"expected one data_lake lifecycle configuration, found {len(blocks)}"
    return blocks[0]


def _uncommented(text: str) -> str:
    """The text without its comments; a comment marker inside a string stays."""
    return _STRING_OR_COMMENT_RE.sub(lambda m: m.group(1) or "", text)


def _body(text: str) -> str:
    """Text with all whitespace runs collapsed, so layout never decides a verdict."""
    return " ".join(text.split())


def _rule_inner(rule: str) -> str:
    """One rule's inside, each ${...} written $<...> so that only block braces remain."""
    return re.sub(r"\$\{([^{}]*)\}", r"$<\1>", rule[rule.index("{") + 1 : rule.rindex("}")])


def _nested_blocks(rule: str) -> dict[str, str]:
    """{block name: collapsed body} for each block directly inside one rule; a repeated block name fails."""
    inner = _rule_inner(rule)
    found: dict[str, str] = {}
    for match in re.finditer(r"(\w+)\s*\{([^{}]*)\}", inner):
        assert match.group(1) not in found, f"{match.group(1)} appears twice in the rule"
        found[match.group(1)] = _body(match.group(2))
    return found


def assert_package_rule(file_texts: dict[str, str]) -> None:
    file_texts = {name: _uncommented(text) for name, text in file_texts.items()}
    declared = [m.group(1) for t in file_texts.values() for m in re.finditer(rf'\b{_LOCAL}\s*=\s*"([^"]*)"', t)]
    assert declared == [_PREFIX], f"{_LOCAL} is not declared once as {_PREFIX!r}: {declared}"
    keys = [k for t in file_texts.values() for k in _S3_KEY_RE.findall(t)]
    stray = [k for k in keys if not k.startswith(f'"{_PREFIX}/')]
    assert keys and not stray, f"an s3_key is outside {_PREFIX}/, so the rule would miss its overwritten copies: {stray}"
    lifecycle = _lifecycle_block(file_texts)
    indirect = re.findall(r"\b(?:dynamic|for_each)\b", lifecycle)
    assert not indirect, f"a rule built indirectly cannot be read as text, so it is refused: {indirect}"
    rules = [r for r in split_rule_blocks(lifecycle) if f"local.{_LOCAL}" in r or f'"{_PREFIX}' in r]
    assert len(rules) == 1, f"expected exactly one rule on the build package prefix, found {len(rules)}"
    rule = rules[0]
    blocks = _nested_blocks(rule)
    assert blocks == _BLOCKS, f"the rule's blocks are not exactly the noncurrent-only shape: {blocks}"
    outer = _body(re.sub(r"\w+\s*\{[^{}]*\}", "", _rule_inner(rule)))
    assert outer == f'id = "{_RULE_ID}" status = "Enabled"', f"the rule carries other arguments: {outer!r}"


def test_lambda_packages_rule_expires_only_noncurrent_versions() -> None:
    assert_package_rule(tf_dir_file_texts(_TERRAFORM_PERSONAL_DIR))


_GOOD = {
    "locals.tf": (
        f'locals {{\n  {_LOCAL} = "{_PREFIX}"\n}}\nresource "aws_lambda_function" "f" {{\n  s3_key = "{_PREFIX}/f.zip"\n}}\n'
    ),
    "main.tf": f"""
resource "aws_s3_bucket_lifecycle_configuration" "data_lake" {{
  bucket = aws_s3_bucket.data_lake.id

  rule {{
    id     = "{_RULE_ID}"
    status = "Enabled"

    filter {{
      prefix = "${{local.{_LOCAL}}}/"
    }}

    noncurrent_version_expiration {{
      noncurrent_days = 30
    }}

    expiration {{
      expired_object_delete_marker = true
    }}

    abort_incomplete_multipart_upload {{
      days_after_initiation = 1
    }}
  }}
}}
""",
}
_RULE_TEXT = _GOOD["main.tf"][_GOOD["main.tf"].index("  rule {") : _GOOD["main.tf"].rindex("}")]

_RED = {
    "no rule": ("main.tf", _RULE_TEXT, ""),
    "second rule on the prefix": ("main.tf", _RULE_TEXT, _RULE_TEXT + _RULE_TEXT),
    "current versions expire by age": ("main.tf", "expired_object_delete_marker = true", "days = 30"),
    "current versions expire by date": ("main.tf", "expired_object_delete_marker = true", 'date = "2027-01-01T00:00:00Z"'),
    "shorter window": ("main.tf", "noncurrent_days = 30", "noncurrent_days = 7"),
    "kept newer versions": ("main.tf", "noncurrent_days = 30", "noncurrent_days = 30\n      newer_noncurrent_versions = 3"),
    "disabled": ("main.tf", 'status = "Enabled"', 'status = "Disabled"'),
    "no trailing slash": ("main.tf", '}/"', '}"'),
    "literal prefix": ("main.tf", f"${{local.{_LOCAL}}}/", f"{_PREFIX}/"),
    "narrower prefix": ("main.tf", '}/"', '}/pr/"'),
    "no delete marker clean-up": ("main.tf", "expired_object_delete_marker = true", ""),
    "no multipart abort": ("main.tf", "days_after_initiation = 1", "days_after_initiation = 7"),
    "transition added": ("main.tf", "    filter {", "    transition {\n      days = 1\n    }\n\n    filter {"),
    "dynamic rule added": ("main.tf", "  rule {", '  dynamic "rule" {\n    content {}\n  }\n\n  rule {'),
    "for_each on the resource": ("main.tf", "  bucket = aws_s3_bucket.data_lake.id", "  for_each = var.buckets"),
    "local renamed away": ("locals.tf", f'{_LOCAL} = "{_PREFIX}"', f'{_LOCAL} = "deploy-records"'),
    "package key outside the prefix": ("locals.tf", f'"{_PREFIX}/f.zip"', '"packages/f.zip"'),
    "package key not a literal": ("locals.tf", f'"{_PREFIX}/f.zip"', "var.package_key"),
    "rule commented out": ("main.tf", _RULE_TEXT, f"/*\n{_RULE_TEXT}*/\n"),
    "local commented out": ("locals.tf", f"  {_LOCAL}", f"  # {_LOCAL}"),
}


def test_the_good_fixture_passes() -> None:
    assert_package_rule(_GOOD)
    commented = _GOOD["main.tf"].replace("    filter {", "    # a } brace\n    /* and { one */\n    filter {")
    assert_package_rule({**_GOOD, "main.tf": commented})


@pytest.mark.parametrize("case", sorted(_RED))
def test_a_changed_rule_fails(case: str) -> None:
    name, old, new = _RED[case]
    assert old in _GOOD[name], case
    with pytest.raises(AssertionError):
        assert_package_rule({**_GOOD, name: _GOOD[name].replace(old, new)})
