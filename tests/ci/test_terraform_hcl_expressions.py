"""Closed argument grammar of the trusted plan's screen (Decision 238 cl.4, PLAN-trusted-plan-screen-tightening)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from scripts.ci import terraform_hcl_expressions as expressions
from scripts.ci import terraform_hcl_screen_policy as policies

ROOT = Path(__file__).resolve().parents[2]
CONFIG = "${path.module}/a.yaml"
ROW = dataclasses.replace(
    policies.default(),
    file_paths=frozenset({CONFIG}),
    open_variables=frozenset({"region", "stage"}),
    index_variables=frozenset({"stage"}),
    readable=frozenset({"aws_lambda_function.timeout", "aws_s3_bucket.bucket", "data.aws_iam_policy_document.json"}),
    fixed_statements=(
        ("locals", "joined", 'format("%s-x", var.closed)'),
        ("resource.aws_sns_topic.one", "name", "local.joined"),
    ),
)
NUMBERS = """locals {
  size    = 5
  doubled = local.size * 2
  text    = "5"
  loop    = local.loop
}
resource "aws_lambda_function" "f" {
  timeout       = local.doubled
  function_name = "f"
}
resource "aws_lambda_function" "g" {
  timeout = var.region
}
"""


def _findings(text: str, **files: str) -> list[tuple[str, str, int]]:
    return expressions.tree_findings({"x.tf": text, **files}, ROW)


def _local(expression: str) -> list[str]:
    """Rules found for one local, beside a file of numbers."""
    return [rule for rule, name, _ in _findings(f"locals {{\n  a = {expression}\n}}\n", **{"n.tf": NUMBERS}) if name == "x.tf"]


@pytest.mark.parametrize(
    "expression",
    [
        '"text"',
        "1.5",
        "-2",
        "true",
        "null",
        "var.region",
        "local.size",
        "path.module",
        "aws_sns_topic.t.arn",
        "aws_s3_bucket.b.bucket",
        "data.aws_iam_policy_document.d.json",
        '"a-${var.region}-${local.size}"',
        '"$${literal}"',
        '"${\n  var.region\n}"',
        '[1, "b", var.region,]',
        "[]",
        '{ a = 1, "b-c" : [var.region] }',
        "{\n    a = 1\n    b = { c = 2 }\n  }",
        "{ a = 1 }.a",
        '{ a = 1 }["a"]',
        "[1, 2][0]",
        "{ one = 1, two = 2 }[var.stage]",
        'flatten([for r in ["a", "b"] : ["x:${r}", r]])',
        "[for r in [{ k = 1 }] : r.k]",
        "jsonencode({ a = length([1]) })",
        f'file("{CONFIG}")',
        f'try(yamldecode(file("{CONFIG}")).key, "")',
        f'try(yamldecode(file("{CONFIG}"))["key"], null)',
        f'try(yamldecode(file("{CONFIG}")).key, 1)',
    ],
)
def test_listed_values_pass(expression: str) -> None:
    assert _local(expression) == []


@pytest.mark.parametrize(
    ("rule", "expression"),
    [
        ("value_not_listed", "var.closed"),
        ("value_not_listed", '"a-${var.closed}"'),
        ("value_not_listed", "local.absent"),
        ("value_not_listed", "local.joined"),
        ("value_not_listed", "aws_sns_topic.t.display_name"),
        ("value_not_listed", "aws_sns_topic.t"),
        ("value_not_listed", "aws_kms_key.k.arn"),
        ("value_not_listed", "data.aws_iam_policy_document.d.id"),
        ("value_not_listed", "path.root"),
        ("value_not_listed", "each.key"),
        ("value_not_listed", "word"),
        ("value_not_listed", "[[for r in [1] : r], r.a.b]"),
        ("expression_form", ""),
        ("expression_form", "1.2.3"),
        ("expression_form", "[1 2]"),
        ("expression_form", "1 2"),
        ("expression_form", "1 == 2"),
        ("expression_form", "=> 1"),
        ("expression_form", "[for k, v in [1] : v]"),
        ("expression_form", "[for 1 in [1] : 1]"),
        ("expression_form", "[for r in [1] : r if r]"),
        ("expression_form", "flatten([[1]]...)"),
        ("object_key_form", "{ (var.region) = 1 }"),
        ("object_key_form", '{ "${var.region}" = 1 }'),
        ("object_key_form", "{ for r in [1] : r => r }"),
        ("call_form", 'format("%s", "a")'),
        ("call_form", 'jsondecode("{}")'),
        ("call_form", f'yamldecode(file("{CONFIG}"))'),
        ("call_form", 'file("b.yaml")'),
        ("call_form", "file(var.region)"),
        ("call_form", 'try(var.region, "")'),
        ("call_form", 'try(yamldecode("a"), "")'),
        ("call_form", f'try(yamldecode(file("{CONFIG}")).key, var.region)'),
        ("call_form", f'try(yamldecode(file("{CONFIG}")).key, "${{var.region}}")'),
        ("index_form", f'try(yamldecode(file("{CONFIG}"))["${{var.region}}"], "")'),
        ("index_form", "{ a = 1 }[var.region]"),
        ("index_form", "{ a = 1 }[local.text]"),
        ("index_form", '{ a = 1 }["${var.stage}"]'),
        ("index_form", "[1][1 - 1]"),
        ("index_form", "[{ a = 1 }][*].a"),
        ("index_form", "[{ a = 1 }].*.a"),
    ],
)
def test_anything_else_is_refused(rule: str, expression: str) -> None:
    assert _local(expression) == [rule]


@pytest.mark.parametrize(
    "expression",
    [
        "1 + 2 * 3 / 4 - 5",
        "(1 + 2) * -3",
        "ceil(local.size / 2) * 2",
        "local.doubled + local.doubled",
        "aws_lambda_function.f.timeout * 1000",
    ],
)
def test_arithmetic_over_numbers_passes(expression: str) -> None:
    assert _local(expression) == []


@pytest.mark.parametrize(
    "expression",
    [
        "var.region * 2",
        "local.text * 2",
        "local.loop + 1",
        "1 + local.absent",
        "aws_lambda_function.g.timeout * 2",
        "aws_lambda_function.absent.timeout * 2",
        "2 * aws_lambda_function.f.function_name",
        'ceil("5")',
        "ceil(var.region)",
        "(var.region)",
        "ceil(1",
        '1 + "2"',
    ],
)
def test_arithmetic_over_anything_else_is_refused(expression: str) -> None:
    assert _local(expression) == ["arithmetic_form"]


def test_arithmetic_is_only_a_whole_argument() -> None:
    assert _local("1 % 2") == ["expression_form"]
    assert _local("[1 + 2]") == ["expression_form"]
    assert _local('"${1 + 2}"') == ["expression_form"]


def _condition(block: str, expression: str) -> list[str]:
    return [
        rule
        for rule, _, _ in _findings(
            f'resource "aws_sns_topic" "t" {{\n  {block} {{\n    precondition {{\n      condition = {expression}\n'
            '      error_message = "m ${var.region}"\n    }\n  }\n}\n'
        )
    ]


@pytest.mark.parametrize(
    "expression",
    [
        '!(var.region == "a") && length(jsonencode(jsondecode("{}"))) <= 10',
        '(var.region != "a" || 1 > 2) && 1 < 2',
        'can(regex("^a", var.region))',
        "true",
    ],
)
def test_condition_operators_and_calls(expression: str) -> None:
    assert _condition("lifecycle", expression) == []
    assert _condition("other", expression) == ([] if expression == "true" else [_condition("other", expression)[0]])


@pytest.mark.parametrize(
    ("rule", "expression"),
    [
        ("value_not_listed", 'var.closed == "a"'),
        ("value_not_listed", 'self.name == "a"'),
        ("expression_form", "true ? true : false"),
        ("expression_form", "1 + 1 == 2"),
        ("expression_form", "(true"),
        ("call_form", 'lower("A") == "a"'),
    ],
)
def test_condition_refusals(rule: str, expression: str) -> None:
    assert _condition("lifecycle", expression) == [rule]


def test_variable_blocks() -> None:
    good = (
        'variable "stage" {\n  type = list(string)\n  default = "x"\n'
        '  validation {\n    condition = var.stage == "x"\n    error_message = "m"\n  }\n}\n'
    )
    assert _findings(good) == []
    for kind in ("object({})", "list()", "text", '"string"', "list(string", "string number"):
        assert [rule for rule, _, _ in _findings(good.replace("list(string)", kind))] == ["expression_form"]


def test_static_names() -> None:
    names = (
        'resource "aws_sns_topic" "t" {\n  depends_on = [aws_s3_bucket.b, aws_sns_topic.one,]\n'
        '  lifecycle {\n    ignore_changes = [tags, tags["a"]]\n  }\n}\n'
        "moved {\n  from = aws_sns_topic.a\n  to = aws_sns_topic.b\n}\n"
        "removed {\n  from = aws_sns_topic.c\n  lifecycle {\n    destroy = false\n  }\n}\n"
    )
    assert _findings(names) == []
    assert _findings(names.replace('[tags, tags["a"]]', "all")) == []
    for bad in ('"tags"', "[]", "tags tags", "lower(tags)", "[tags, 1]"):
        assert [rule for rule, _, _ in _findings(names.replace('[tags, tags["a"]]', bad))] == ["expression_form"]
    assert [rule for rule, _, _ in _findings("locals {\n  depends_on = [aws_s3_bucket.b]\n}\n")] == ["value_not_listed"]


def test_fixed_statement_passes_only_word_for_word_and_in_place() -> None:
    fixed = (
        'locals {\n  joined = format( # note\n    "%s-x",\n    var.closed)\n}\n'
        'resource "aws_sns_topic" "one" {\n  name = local.joined\n}\n'
    )
    assert _findings(fixed) == []
    assert [rule for rule, _, _ in _findings(fixed.replace("%s-x", "%s-y"))] == ["call_form"]
    assert [rule for rule, _, _ in _findings(fixed.replace('"one"', '"two"'))] == ["value_not_listed"]
    assert [rule for rule, _, _ in _findings(fixed.replace("name =", "display_name ="))] == ["value_not_listed"]
    assert _findings(fixed.replace("local.joined", '"plain"')) == []


@pytest.mark.parametrize(
    "text",
    [
        "a = 1\n",
        "locals {\n  a\n}\n",
        "locals {\n  a b = 1\n}\n",
        'locals {\n  "a" = 1\n}\n',
        "locals {\n  1 = 1\n}\n",
        "locals {\n  = 1\n}\n",
        'resource "aws_sns_topic" "${var.region}" {\n}\n',
        "{\n}\n",
        "locals {\n  a = 1\n}\n}\n",
        "locals {\n  nested }\n}\n",
    ],
)
def test_every_token_belongs_to_a_block_or_an_argument(text: str) -> None:
    assert [rule for rule, _, _ in _findings(text)][:1] in (["statement_form"], ["unbalanced_braces"])


def test_a_bracket_left_open_to_the_end_of_the_file_is_refused() -> None:
    assert [rule for rule, _, _ in _findings("locals {\n  a = [1\n}")] == ["expression_form"]


def test_findings_name_the_file_and_line() -> None:
    text = 'locals {\n  a = 1\n  b = [\n    "x",\n    var.closed,\n  ]\n}\nresource "aws_sns_topic" "t" { name = "}" }\n'
    assert _findings(text, **{"bad.tf": "locals {\n  a = <<X\n}\n"}) == [
        ("heredoc", "bad.tf", 2),
        ("value_not_listed", "x.tf", 5),
    ]


def test_files_from_main_and_other_files_are_not_read() -> None:
    files = {"providers.tf": 'provider "aws" {\n  region = var.closed\n}\n', "README.md": "var.closed ="}
    assert expressions.tree_findings(files, ROW) == []


@pytest.mark.parametrize("root", sorted(policies.POLICIES))
def test_real_roots_pass_and_any_unlisted_read_in_them_fails(root: str) -> None:
    policy = policies.POLICIES[root]
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted((ROOT / root).glob("*.tf"))}
    assert expressions.tree_findings(files, policy) == []
    for name in sorted(set(files) - policy.main_only_files):
        if "= var." in files[name]:
            changed = files[name].replace("= var.", "= var.not_listed_", 1)
            assert [f[:2] for f in expressions.tree_findings({**files, name: changed}, policy)] == [("value_not_listed", name)]
