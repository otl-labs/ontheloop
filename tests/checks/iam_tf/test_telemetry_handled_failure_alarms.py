"""Standing guard for the alarms on failed and refused telemetry calls (PLAN-telemetry-failure-alarms, rec-6630).

The three telemetry functions answer their own 5xx, so AWS/Lambda Errors stays zero and Url5xxCount sees only the
Function URL route. Each alarm predicate is a pure function of HCL text with red cases on the real blocks. The two errors
alarms are pinned field by field in test_ducklake_writer_error_alarms.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest

from scripts.telemetry_capture.transport import RETRY_STATUSES
from src.common import ducklake_metrics as metrics
from src.common.ducklake_reader_retry import BUSY_MAX_ATTEMPTS
from tests.fixtures.terraform_hcl_blocks import _TERRAFORM_PERSONAL_DIR, find_resource_block

_ALARMS = _TERRAFORM_PERSONAL_DIR / "ducklake_telemetry_call_alarms.tf"
_CONTENT_TF = _TERRAFORM_PERSONAL_DIR.parent / "bootstrap" / "telemetry_content_reader.tf"
_CONTENT_NAME = re.compile(r'^\s*ducklake_telemetry_content_function\s*=\s*"([^"]+)"', re.MULTILINE)
_COMMON = {
    "evaluation_periods": "4",
    "datapoints_to_alarm": "1",
    "statistic": '"Sum"',
    "treat_missing_data": '"notBreaching"',
    "alarm_actions": "[aws_sns_topic.alerts.arn]",
    "ok_actions": "[aws_sns_topic.alerts.arn]",
}
_FAILURES = {
    **_COMMON,
    "alarm_name": '"ducklake-telemetry-content-failures"',
    "comparison_operator": '"GreaterThanThreshold"',
    "threshold": "0",
    "period": "900",
    "metric_name": f'"{metrics.HANDLED_FAILURES}"',
    "namespace": f'"{metrics.INVOCATION_NAMESPACE}"',
    "FunctionName": "local.ducklake_telemetry_content_function",
}
_THROTTLES = {
    **_COMMON,
    "comparison_operator": '"GreaterThanOrEqualToThreshold"',
    "period": "300",
    "metric_name": '"Throttles"',
    "namespace": '"AWS/Lambda"',
}


def _refused(name: str, function: str, threshold: int) -> dict[str, str]:
    return {
        **_THROTTLES,
        "alarm_name": f'"ducklake-telemetry-{name}-refused"',
        "threshold": str(threshold),
        "FunctionName": function,
    }


# The bar follows what each client absorbs: the read client retries a refusal, the writer's client does not.
_REFUSED = {
    "reader": _refused("reader", "aws_lambda_function.ducklake_telemetry_reader.function_name", BUSY_MAX_ATTEMPTS),
    "writer": _refused("writer", "aws_lambda_function.ducklake_telemetry_writer.function_name", 1),
    "content": _refused("content", "local.ducklake_telemetry_content_function", 5 * BUSY_MAX_ATTEMPTS),
}


def _text() -> str:
    return _ALARMS.read_text(encoding="utf-8")


def _block(name: str) -> str:
    return find_resource_block(_text(), "aws_cloudwatch_metric_alarm", name)


def defects(block: str, expected: dict[str, str]) -> list[str]:
    actual = dict(re.findall(r"^\s*(\w+)\s*=\s*(\S.*?)\s*$", block, re.MULTILINE))
    return [key for key, value in expected.items() if actual.get(key) != value]


def test_every_telemetry_function_alarms_on_handled_failures_and_throttles() -> None:
    assert defects(_block("ducklake_telemetry_content_failures"), _FAILURES) == []
    for name in ("reader", "writer"):
        tf = (_TERRAFORM_PERSONAL_DIR / f"ducklake_telemetry_{name}.tf").read_text(encoding="utf-8")
        block = find_resource_block(tf, "aws_cloudwatch_metric_alarm", f"ducklake_telemetry_{name}_errors")
        assert f'metric_name = "{metrics.HANDLED_FAILURES}"' in block and "FILL(m3, 0)" in block
    for name, expected in _REFUSED.items():
        assert defects(_block(f"ducklake_telemetry_{name}_refused"), expected) == [], name


def test_the_writers_client_still_gives_up_at_the_first_refusal() -> None:
    assert 500 not in RETRY_STATUSES, "the writer's client now retries the gateway's 500: raise the writer's bar"


def test_the_content_function_name_is_the_one_bootstrap_declares() -> None:
    here, there = (_CONTENT_NAME.findall(text) for text in (_text(), _CONTENT_TF.read_text(encoding="utf-8")))
    assert len(here) == 1 and here == there


def test_the_writer_contract_names_the_count_and_its_alarm() -> None:
    contract = (_TERRAFORM_PERSONAL_DIR.parents[1] / "docs/contracts/ducklake_telemetry_writer.yaml").read_text(
        encoding="utf-8"
    )
    claim = f"{metrics.HANDLED_FAILURES} by FunctionName (namespace {metrics.INVOCATION_NAMESPACE})"
    assert f"{claim}, which ducklake-telemetry-writer-errors reads" in contract
    assert "through Url5xxCount" not in contract


def test_every_alarm_name_is_one_the_apply_role_may_write() -> None:
    names = re.findall(r'^\s*alarm_name\s*=\s*"([^"]+)"', _text(), re.MULTILINE)
    assert len(names) == 4 and all(name.startswith("ducklake-") for name in names)


_RED: list[tuple[str, dict[str, str], Callable[[str], str], str]] = [
    ("content_failures", _FAILURES, lambda b: b.replace('"HandledFailures"', '"Errors"'), "metric_name"),
    ("content_failures", _FAILURES, lambda b: b.replace('"DuckLakeInvocation"', '"AWS/Lambda"'), "namespace"),
    ("content_failures", _FAILURES, lambda b: b.replace("threshold           = 0", "threshold           = 5"), "threshold"),
    ("reader_refused", _REFUSED["reader"], lambda b: b.replace('"Throttles"', '"Errors"'), "metric_name"),
    (
        "reader_refused",
        _REFUSED["reader"],
        lambda b: b.replace("telemetry_reader.function_name", "telemetry_writer.function_name"),
        "FunctionName",
    ),
    (
        "content_refused",
        _REFUSED["content"],
        lambda b: b.replace("ok_actions    = [aws_sns_topic.alerts.arn]", "ok_actions    = []"),
        "ok_actions",
    ),
]


@pytest.mark.parametrize(("name", "expected", "mutate", "defect"), _RED, ids=[f"{r[0]}-{r[3]}" for r in _RED])
def test_a_changed_alarm_is_red(name: str, expected: dict[str, str], mutate: Callable[[str], str], defect: str) -> None:
    assert defects(mutate(_block(f"ducklake_telemetry_{name}")), expected) == [defect]
