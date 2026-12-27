"""Mirror test of _deploy_channel_tf.py: what counts as a function, its name and its coupling (rec-6949)."""

from __future__ import annotations

import pytest

from scripts.checks.ops_governance._deploy_channel_tf import lambda_functions, local_values, plain_string
from scripts.ci.terraform_hcl_lexer import lex

_LIFECYCLE = "lifecycle {\n    ignore_changes = [source_code_hash]\n  }"


def _function(body: str) -> str:
    return f'resource "aws_lambda_function" "f" {{\n  {body}\n}}\n'


@pytest.mark.parametrize(
    ("body", "decoupled"),
    [
        (_LIFECYCLE, True),
        ("lifecycle { ignore_changes = [source_code_hash] }", True),
        ("lifecycle {\n    ignore_changes = [\n      tags,\n      source_code_hash,\n    ]\n  }", True),
        ('lifecycle {\n    ignore_changes = ["source_code_hash"]\n  }', True),
        ("ignore_changes = [source_code_hash]", False),
        ("lifecycle {\n    ignore_changes = [source_code_hash_v2]\n  }", False),
        ('lifecycle {\n    ignore_changes = [tags["source_code_hash"]]\n  }', False),
        ("lifecycle {\n    ignore_changes = all\n  }", False),
        (f"environment {{\n    {_LIFECYCLE}\n  }}", False),
        ('description = "}"\n  ' + _LIFECYCLE, True),
    ],
    ids=["block", "one-line", "list", "quoted", "no-lifecycle", "longer-name", "index", "all", "nested", "brace-in-string"],
)
def test_decoupled_only_by_its_own_lifecycle_block(body: str, decoupled: bool) -> None:
    assert [f.decoupled for f in lambda_functions(lex(_function(body)))] == [decoupled]


@pytest.mark.parametrize(
    ("body", "name"),
    [
        ('function_name = "a"', "a"),
        ('# function_name = "listed"\n  function_name = "a"', "a"),
        ('environment {\n    function_name = "listed"\n  }\n  function_name = "a"', "a"),
        ('function_name = "a-${var.x}"', None),
    ],
    ids=["plain", "comment-first", "nested-first", "interpolated"],
)
def test_name_is_the_functions_own_argument(body: str, name: str | None) -> None:
    (function,) = lambda_functions(lex(_function(body)))
    assert function.name is not None
    assert plain_string(function.name) == name


def test_function_without_a_name_is_still_listed() -> None:
    assert [(f.label, f.name) for f in lambda_functions(lex(_function(_LIFECYCLE)))] == [("f", None)]


def test_local_values_keeps_every_assignment() -> None:
    values = local_values(lex('locals {\n  a = "1"\n  m = {\n    b = "2"\n  }\n}\nlocals {\n  a = "3"\n}\n'))
    assert [plain_string(v) for v in values["a"]] == ["1", "3"]
    assert sorted(values) == ["a", "m"]
