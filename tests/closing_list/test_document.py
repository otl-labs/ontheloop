"""A closing list's shape and which recs may stand on one (docs/contracts/recommendation-relevance.yaml closing_lists)."""

from __future__ import annotations

from typing import Any

import pytest

from scripts.closing_list import document
from scripts.session import merge_checks

DAY = "2027-01-04"


def row(rec: str = "rec-10", **over: Any) -> dict[str, Any]:
    base = {
        "id": rec,
        "claim": "done",
        "priority": "Low",
        "title": "Tidy the widget",
        "file": "a.py",
        "context": "It is untidy.",
    }
    return {**base, "acceptance": "", **over}


OTHER = {"id": "rec-20", "status": "open", "priority": "Low", "title": "Tidy all", "context": "All.", "acceptance": ""}


def test_a_dumped_list_parses_back_unchanged() -> None:
    rows = [row(context="line one\n\n  indented: 'x'\n"), row("rec-11", claim="duplicate", other=OTHER)]
    assert document.parse(document.dump(DAY, rows), DAY)["recs"] == rows


@pytest.mark.parametrize(
    ("rows", "said"),
    [
        ([], "at least one row"),
        ([row(f"rec-{n}") for n in range(1, 22)], "over the limit of 20"),
        ([row(), row()], "listed twice: rec-10"),
        ([row(priority="High")], "priority High of rec-10"),
        ([row(claim="replaced", other={**OTHER, "priority": "Critical"})], "priority Critical of rec-20"),
        ([row(claim="replaced", other={**OTHER, "context": "An exploit."})], "reads as security work"),
        ([row(claim="finished")], "claim 'finished'"),
        ([row("REC-1")], "not a rec id"),
        ([row(title="")], "title and context hold text"),
        ([row(extra="x")], "keys are not exactly"),
        ([row(other=OTHER)], "keys are not exactly"),
        ([row(claim="replaced")], "keys are not exactly"),
        ([row(claim="replaced", other={**OTHER, "id": "rec-10"})], "other names no second rec"),
        (
            [row(claim="duplicate", other={**OTHER, "status": "closed"})],
            "rec-20, the rec that would keep the work, is not open",
        ),
        ([row(claim="duplicate", other=OTHER), row("rec-20")], "rec-20 would keep another rec's work"),
        ([row(context="Anyone could exploit this.")], "reads as security work"),
        ([row(context="Ask ann.lee@example.org.")], "may not be public \\(email address\\)"),
        ([row(title="Ring +44 20 7946 0000")], "may not be public \\(phone number\\)"),
        ([row(context="Open to 192.0.2.7 only.")], "may not be public \\(network address\\)"),
        ([row(file="https://abc123.execute-api.eu-west-2.amazonaws.com/x")], "may not be public \\(private host\\)"),
        ([row(context=f"{'External' + 'Id'}: made-up-token")], "may not be public \\(trust token\\)"),
        ([row(context="x.lambda-url.eu-west-2.on.aws")], "may not be public \\(private host\\)"),
        ([row(context="ep-calm-1.eu-west-2.aws.neon.tech")], "may not be public \\(private host\\)"),
        ([row(context="x" * 12001)], "over 12000 characters"),
    ],
)
def test_a_wrong_list_is_refused_with_its_reason(rows: list[dict[str, Any]], said: str) -> None:
    with pytest.raises(ValueError, match=said):
        document.parse(document.dump(DAY, rows), DAY)


def test_the_date_is_the_file_name_and_the_yaml_is_plain() -> None:
    text = document.dump(DAY, [row()])
    with pytest.raises(ValueError, match="is not the file's name"):
        document.parse(text, "2027-01-11")
    with pytest.raises(ValueError, match="alias or anchor"):
        document.parse("a: &x 1\nb: *x\n")
    with pytest.raises(ValueError, match="does not parse"):
        document.parse("a: [")
    with pytest.raises(ValueError, match="keys are not exactly"):
        document.parse("- 1\n")
    with pytest.raises(ValueError, match="schema_version is not 1; date 'soon' is no date"):
        document.parse(document.dump("soon", [row()]).replace("schema_version: 1", "schema_version: 2"))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("schema_version: 1\n", "# a note the screen never reads\nschema_version: 1\n"),
        ("  context: It is untidy.\n", "  context: Unscreened.\n  context: It is untidy.\n"),
        ("  context: It is untidy.\n", "  <<: {context: Unscreened.}\n  context: It is untidy.\n"),
        ("schema_version: 1\n", "schema_version: true\n"),
    ],
)
def test_the_file_holds_nothing_the_screen_does_not_read(old: str, new: str) -> None:
    text = document.dump(DAY, [row()])
    assert old in text
    with pytest.raises(ValueError, match="not the text that make writes"):
        document.parse(text.replace(old, new), DAY)


def test_plain_technical_text_is_no_private_value() -> None:
    text = "Pin v1.2.3, call logs.eu-west-2.amazonaws.com, thank @someone, add +1 row (Decision 290 cl.2)."
    assert document.kept_off(row(context=text), []) == []


def test_a_held_or_security_tag_keeps_a_rec_off() -> None:
    assert document.kept_off(row(), ["platform"]) == []
    assert document.kept_off(row(), ["paused"]) == ["it carries the tag paused"]
    assert "security work" in document.kept_off(row(), ["security"])[0]
    assert "security work" in document.kept_off(row(), [], ("security",))[0]


def test_the_folder_of_the_contract_is_the_folder_the_gate_knows() -> None:
    assert merge_checks.CLOSING_LIST_RE.fullmatch(f"{document.folder()}2027-01-04.yaml")
