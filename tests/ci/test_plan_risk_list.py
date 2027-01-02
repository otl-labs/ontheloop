"""The approver's list: every change by name, risky ones first, labelled from one closed table."""

from __future__ import annotations

import pytest

from scripts.ci import plan_risk_list
from tests.ci.approval_page_fixtures import MIXED, change


def test_risky_changes_come_first_in_the_stated_order() -> None:
    risky, other = plan_risk_list.risk_list({"resource_changes": MIXED})
    assert [line.rsplit(" -- ", 1)[1] for line in risky] == [
        "delete",
        "access and trust",
        "storage expiry",
        "versioning",
        "public access",
        "storage and topic policy",
        "timer",
    ]
    assert other == [
        "- aws_lambda_function.worker (aws_lambda_function) [update]",
        "- aws_made_up_thing.new (aws_made_up_thing) [create]",
    ]


@pytest.mark.parametrize(
    ("rtype", "actions", "expected"),
    [
        ("aws_iam_role", ["update"], ["access and trust"]),
        ("aws_iam_role", ["delete"], ["delete", "access and trust"]),
        ("aws_iam_role", ["delete", "create"], ["delete", "access and trust"]),
        ("aws_lambda_permission", ["create"], ["access and trust"]),
        ("aws_s3_bucket_lifecycle_configuration", ["update"], ["storage expiry"]),
        ("aws_s3_bucket_versioning", ["create"], ["versioning"]),
        ("aws_s3_bucket_public_access_block", ["update"], ["public access"]),
        ("aws_s3_bucket_policy", ["update"], ["storage and topic policy"]),
        ("aws_sns_topic_policy", ["update"], ["storage and topic policy"]),
        ("aws_sqs_queue_policy", ["create"], ["storage and topic policy"]),
        ("aws_cloudwatch_event_rule", ["update"], ["timer"]),
        ("aws_scheduler_schedule", ["create"], ["timer"]),
        ("aws_lambda_function", ["delete"], ["delete"]),
        ("aws_lambda_function", ["update"], []),
        ("aws_made_up_thing", ["create"], []),
        ("AWS_IAM_ROLE", ["update"], []),
        ("aws_iam_role ", ["update"], []),
    ],
)
def test_each_form_has_its_labels(rtype: str, actions: list[str], expected: list[str]) -> None:
    assert plan_risk_list.labels(rtype, actions) == expected


def test_every_label_in_the_table_has_a_place_in_the_order() -> None:
    assert set(plan_risk_list.RISK_LABELS.values()) | {plan_risk_list.DELETE} == set(plan_risk_list.ORDER)


def test_a_line_holds_names_only() -> None:
    entry = change('aws_iam_role.runner["secret-key"]', "aws_iam_role", ["update"])
    entry["type"] = "aws_iam_role"
    risky, _ = plan_risk_list.risk_list({"resource_changes": [entry]})
    assert risky == ["- aws_iam_role.runner[*] (aws_iam_role) [update] -- access and trust"]
    odd = change("aws_x.y", "aws_x <b>`v`", ["update", "leak me"])
    _, other = plan_risk_list.risk_list({"resource_changes": [odd]})
    assert other == ["- aws_x.y (aws_x??b??v?) [update,?]"]


def test_a_change_that_does_nothing_is_not_listed() -> None:
    inert = [change("aws_s3_bucket.a", "aws_iam_role", ["no-op"]), change("data.aws_x.b", "aws_iam_role", ["read"])]
    assert plan_risk_list.risk_list({"resource_changes": inert}) == ([], [])


def test_an_unreadable_plan_prints_nothing(tmp_path, capsys) -> None:
    bad = tmp_path / "plan.json"
    bad.write_text("[]", encoding="utf-8")
    assert plan_risk_list.main([str(bad)]) == 1
    assert capsys.readouterr().out == ""
