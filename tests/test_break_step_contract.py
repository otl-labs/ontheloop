"""/plan states which input forms a matcher covers, and /implement tries to get past it before the first push (rec-7458).

Pins listed phrases of two fixed files, which is a closed list.
"""

import re
from pathlib import Path

import yaml

_PLAN_CMD = Path(".claude/commands/plan.md")
_IMPLEMENT_CMD = Path(".claude/commands/implement.md")
_HEADING = "### Break step (code that matches its input)"
_EFFORT_LEVEL = re.compile(r"\b(low|medium|high|xhigh|max) effort\b")


def _section(path: Path, start: str, end: str) -> str:
    text = path.read_text(encoding="utf-8")
    assert text.count(f"\n{start}") == 1, start
    after = text.index(f"\n{start}") + 1
    return re.sub(r"\s+", " ", text[after : text.index(f"\n{end}", after)])


def test_plan_states_the_input_forms_a_matcher_covers() -> None:
    step5 = _section(_PLAN_CMD, "## Step 5:", "## Step 6:")
    rule = step5[step5.index("**Code that matches its input.**") :]
    for phrase in (
        "adds or changes what a check, scanner, finder, parser, grader or hook matches",
        "or relies on one for something new",
        "one acceptance criterion begins `Covers:`",
        "then `Not covered:` and the forms it does not",
        "in quotes because YAML reads the colons",
        "Write any, every, only or never about such code only over a closed list",
        "A pure move or rename needs no such criterion",
    ):
        assert phrase in rule, phrase
    example = re.search(r"`(\"Covers: [^`]+ Not covered: [^`]+\")`", rule)
    assert example is not None
    assert isinstance(yaml.safe_load(f"- {example[1]}")[0], str)
    assert not _EFFORT_LEVEL.search(rule)


def test_implement_breaks_input_matching_code_before_the_first_push() -> None:
    step4 = _section(_IMPLEMENT_CMD, "## Step 4:", "## Step 5:")
    assert step4.index("Produce the VP Compliance Table") < step4.index(_HEADING)
    step = step4[step4.index(_HEADING) :]
    for phrase in (
        "Applies when the plan has a `Covers:` acceptance criterion, or when the diff does what plan.md Step 5 names",
        "Once the plan's other verification steps pass, and before the full tier and the first push",
        "Run the code on each input; reading it does not count",
        "This is one round, with no second one after the fixes",
        "with a test case that fails without the fix",
        "Never narrow `Covers:` instead (Decision 235 cl.1)",
        "file one recommendation for all of them together",
        "counts inputs, so fixed and filed add up to got through",
        "`Break step: tried N, got through N, fixed N, filed N, effort E`",
        "E is what `echo $CLAUDE_EFFORT` prints, or unknown when it prints nothing",
        "`Break step: not run, <reason>`",
        "gives no verdict and gates nothing",
    ):
        assert phrase in step, phrase
    assert not _EFFORT_LEVEL.search(step)
