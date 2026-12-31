"""The main ruleset ends a code owner's approval when a later push changes the pull request's diff (rec-7651)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.fixtures.terraform_hcl_blocks import find_resource_block

_REPO_TF = Path(__file__).resolve().parents[3] / "terraform" / "github" / "repo.tf"
_REQUIRED = ("require_code_owner_review", "dismiss_stale_reviews_on_push")
_STRING_OR_COMMENT = re.compile(r'("(?:\\.|[^"\\\n])*")|/\*.*?\*/|#[^\n]*|//[^\n]*', re.DOTALL)


def _assert_a_later_change_ends_the_approval(text: str) -> None:
    code = _STRING_OR_COMMENT.sub(lambda match: match[1] or "", text)
    ruleset = find_resource_block(code, "github_repository_ruleset", "main_protection")
    indirect = re.search(r"(?m)^\s*(count|for_each|ignore_changes|dynamic)\b", ruleset)
    assert not indirect, f"main-protection must be written out, not set through {indirect[1]}"
    assert re.search(r'(?m)^\s*enforcement\s*=\s*"active"\s*$', ruleset), "main-protection is not active"
    rules = re.findall(r"(?m)^\s*pull_request\s*\{([^{}]*)\}", ruleset)
    assert len(rules) == 1, f"main-protection has {len(rules)} pull_request rules"
    values = dict(re.findall(r"(?m)^\s*(\w+)\s*=\s*(\S+)\s*$", rules[0]))
    wrong = {key: values.get(key) for key in _REQUIRED if values.get(key) != "true"}
    assert not wrong, f"main-protection's pull_request rule must set these to true (Decision 323 clause 2): {wrong}"


def test_a_later_change_ends_the_operators_approval() -> None:
    _assert_a_later_change_ends_the_approval(_REPO_TF.read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", _REQUIRED)
@pytest.mark.parametrize("edit", ["false", "removed", "commented"])
def test_the_rule_fails_without_either_key(key: str, edit: str) -> None:
    line = re.compile(rf"(?m)^(\s*)({key}\s*=\s*)true\s*?$")
    swap = {"false": r"\1\2false", "removed": "", "commented": r"\1# \2true"}[edit]
    text, count = line.subn(swap, _REPO_TF.read_text(encoding="utf-8"))
    assert count == 1
    with pytest.raises(AssertionError, match=key):
        _assert_a_later_change_ends_the_approval(text)


def _edited(old: str, new: str) -> str:
    text = _REPO_TF.read_text(encoding="utf-8")
    assert old in text
    return text.replace(old, new, 1)


_DISMISS = "dismiss_stale_reviews_on_push     = true"
_NAME = 'name        = "main-protection"'


@pytest.mark.parametrize("comment", ["# why", "// why", "/* why */"])
def test_a_trailing_comment_keeps_the_rule(comment: str) -> None:
    _assert_a_later_change_ends_the_approval(_edited(_DISMISS, f"{_DISMISS} {comment}"))


@pytest.mark.parametrize(
    ("old", "new", "named"),
    [
        (_DISMISS, f"/*\n      {_DISMISS}\n      */", "dismiss_stale_reviews_on_push"),
        ("    pull_request {", "    /* pull_request {", "pull_request rules"),
        ('enforcement = "active"', '/*\n  enforcement = "active"\n  */\n  enforcement = "disabled"', "not active"),
        (_NAME, f"count = 0\n  {_NAME}", "count"),
        (_NAME, f"{_NAME}\n  lifecycle {{\n    ignore_changes = [rules]\n  }}", "ignore_changes"),
        ("    pull_request {", '    dynamic "pull_request" {\n    }\n    pull_request {', "dynamic"),
    ],
)
def test_the_rule_fails_when_repo_tf_no_longer_states_it(old: str, new: str, named: str) -> None:
    text = _edited(old, new)
    if named == "pull_request rules":
        text = text.replace("    required_status_checks {", "    */\n    required_status_checks {", 1)
    with pytest.raises(AssertionError, match=named):
        _assert_a_later_change_ends_the_approval(text)
