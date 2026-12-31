"""The one place a reviewer's string is made plain for a check (rec-7621)."""

from __future__ import annotations

import json

from scripts.personas import findings_record, override, post_verdict, rescout, shown_text

SHA = "e" * 40
FP = "v1:" + "0" * 64
PLAN = "docs/plans/PLAN-a.yaml"
ENDING = "a --> <b>"


def test_span_is_one_code_span_cut_to_length() -> None:
    assert shown_text.span("") == "" and shown_text.span(" \u2028\n ") == ""
    assert shown_text.span("a\n`b`\u2028  c") == "`a 'b' c`"
    assert shown_text.span("x" * 500) == "`" + "x" * 500 + "`"
    assert shown_text.span("x" * 501) == "`" + "x" * 500 + shown_text.CUT_MARK + "`"
    assert shown_text.span("abcd", limit=2) == "`ab [cut]`"


def test_block_keeps_leading_machine_lines_and_fences_the_rest() -> None:
    machine = ["<!-- persona-verdict v1 {} -->", "<!-- persona-verdict-input v1 {} -->"]
    text = "\n".join([*machine, "- a: ```", "<!-- persona-verdict later -->"])
    assert shown_text.block(text, 1000) == "\n".join(
        [*machine, "```text", "- a: '''", "<!-- persona-verdict later -->", "```"]
    )
    assert shown_text.block(None, 10) is None and shown_text.block("", 10) == ""
    assert shown_text.block("\n".join(machine), 1000) == "\n".join(machine)
    cut = shown_text.block("\n".join([*machine, *["y" * 20] * 50]), 200)
    assert cut is not None and len(cut) <= 200 and "y" * 20 in cut
    assert cut.endswith(f"\n{shown_text.CUT_LINE}\n```")
    full = "\n".join([*machine, "```text", "z" * 9, "```"])
    assert shown_text.block("\n".join([*machine, "z" * 9]), len(full)) == full
    assert shown_text.block("\n".join([*machine, "z" * 9]), len("\n".join(machine)) + 3) == "\n".join(machine)


def test_machine_lines_stay_one_comment_and_parse_back() -> None:
    record = override.render_record("plan_critic", SHA, "REVISE", [ENDING], "1")
    given = rescout.render_input("decision_scout", SHA, "BLOCK", [], {ENDING: FP}, "1", None)
    marker = post_verdict.BINDING_PREFIX + shown_text.machine_json({"v": ENDING}, sort_keys=True) + " -->"
    approved = {"run_id": 70, "approver": ENDING, "approved_at": "t", "url": "u"}
    mark = post_verdict._override_form(approved, "BLOCK", ["c:1"], record)[2].split("\n")[-1]
    for line in (record, given, marker, mark):
        assert line.endswith(" -->") and line.count("-->") == 1 and "<b>" not in line
    parsed = override.parse_record(record)
    assert parsed is not None and parsed["blocking_ids"] == [ENDING]
    read = rescout.parse_input(given)
    assert read is not None and read["fingerprints"] == {ENDING: FP}
    assert json.loads(marker.removeprefix(post_verdict.BINDING_PREFIX).removesuffix(" -->")) == {"v": ENDING}
    assert mark.startswith(override.OVERRIDE_PREFIX)
    assert json.loads(mark.removeprefix(override.OVERRIDE_PREFIX).removesuffix(" -->"))["approver"] == ENDING


def test_readers_read_a_shaped_text_and_a_pre_change_text() -> None:
    record = override.render_record("plan_critic", SHA, "REVISE", ["a:1"], "1")
    given = rescout.render_input("plan_critic", SHA, "REVISE", [], {PLAN: FP}, "1", None)
    found = findings_record.render({"route": "plan_critic", "run_ref": "r", "run_outcome": "verdict"}, None)
    before = "\n".join([record, given, found, "- a:1: a `quoted` title"])
    shaped = shown_text.block(before, post_verdict.TEXT_LIMIT)
    assert shaped is not None and shaped != before
    for reader in (override.parse_record, rescout.parse_input, findings_record.parse):
        assert reader(shaped) == reader(before) is not None
    assert override.finding_titles(before) == {"a:1": "a `quoted` title"}
    assert override.finding_titles(shaped) == {"a:1": "a 'quoted' title"}
