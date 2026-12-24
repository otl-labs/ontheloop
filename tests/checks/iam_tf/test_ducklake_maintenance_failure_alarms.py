"""Standing guard for the maintenance failure alarms (PLAN-maintenance-failure-alarms, rec-3908).

A crashed, timed-out or dropped run emits no DuckLakeMaintenance metric, so its alarm sums the AWS/Lambda metrics. A pass
that deleted nothing reports a negative GcDrainCutoffDays (Decision 193). Each predicate is a pure function of HCL text
with red cases on the real blocks. The merge alarm is pinned in test_ducklake_maintenance_tf_invariants.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest
import yaml

from src.lambdas.ducklake_maintenance._shared import CATALOG_METRICS
from tests.fixtures.terraform_hcl_blocks import _TERRAFORM_PERSONAL_DIR, find_resource_block

_TF = _TERRAFORM_PERSONAL_DIR / "ducklake_maintenance_failure_alarms.tf"
_CONTRACT = _TERRAFORM_PERSONAL_DIR.parents[1] / "docs" / "contracts" / "ducklake_maintenance.yaml"
_THRESHOLD_SHAPE_RE = re.compile(r"[<>]\s*\d|\d+\s*(?:%|GiB|GB|MB|bytes|files)", re.IGNORECASE)
_FAILURES = "ducklake_maintenance_function_failures"
_STUCK_OPS = "ducklake_maintenance_gc_ops_stuck"
_STUCK_TELEMETRY = "ducklake_telemetry_gc_stuck"
_FAILURE_FIELDS = {
    "alarm_name": '"ducklake-maintenance-function-failures"',
    "comparison_operator": '"GreaterThanThreshold"',
    "evaluation_periods": "1",
    "threshold": "0",
    "treat_missing_data": '"notBreaching"',
    "expression": '"FILL(m1, 0) + FILL(m2, 0)"',
    "return_data": "true",
    "alarm_actions": "[aws_sns_topic.alerts.arn]",
    "ok_actions": "[aws_sns_topic.alerts.arn]",
}
_STUCK_FIELDS = {
    "metric_name": '"GcDrainCutoffDays"',
    "namespace": '"DuckLakeMaintenance"',
    "statistic": '"Minimum"',
    "comparison_operator": '"LessThanThreshold"',
    "threshold": "0",
    "evaluation_periods": "1",
    "period": "3600",
    "treat_missing_data": '"notBreaching"',
    "alarm_actions": "[aws_sns_topic.alerts.arn]",
    "ok_actions": "[aws_sns_topic.alerts.arn]",
}


def _block(name: str) -> str:
    return find_resource_block(_TF.read_text(encoding="utf-8"), "aws_cloudwatch_metric_alarm", name)


def _fields(text: str) -> dict[str, str]:
    return dict(re.findall(r"^\s*(\w+)\s*=\s*(\S.*?)\s*$", text, re.MULTILINE))


def _field_defects(text: str, expected: dict[str, str]) -> list[str]:
    actual = _fields(text)
    return [key for key, value in expected.items() if actual.get(key) != value]


def failure_defects(block: str) -> list[str]:
    defects = _field_defects(block, _FAILURE_FIELDS)
    queries = {_fields(q).get("id"): _fields(q) for q in block.split("metric_query {")[1:]}
    for query_id, metric in (("m1", "Errors"), ("m2", "AsyncEventsDropped")):
        expected = {
            "metric_name": f'"{metric}"',
            "namespace": '"AWS/Lambda"',
            "period": "3600",
            "stat": '"Sum"',
            "FunctionName": "aws_lambda_function.ducklake_maintenance.function_name",
        }
        query = queries.get(f'"{query_id}"', {})
        defects += [f"{query_id}.{key}" for key, value in expected.items() if query.get(key) != value]
    return defects


def stuck_defects(block: str, *, telemetry: bool) -> list[str]:
    defects = _field_defects(block, _STUCK_FIELDS)
    expected = "local.ducklake_telemetry_prod_meta_schema" if telemetry else None
    if _fields(block).get("MetaSchema") != expected or ("dimensions" in block) != telemetry:
        defects.append("dimensions")
    return defects


def test_function_failure_alarm_sums_errors_and_dropped_events() -> None:
    assert failure_defects(_block(_FAILURES)) == []


def test_stuck_cleanup_alarms_fire_on_the_nothing_fits_sentinel() -> None:
    assert stuck_defects(_block(_STUCK_OPS), telemetry=False) == []
    assert stuck_defects(_block(_STUCK_TELEMETRY), telemetry=True) == []


def test_the_telemetry_stuck_alarm_reads_a_metric_its_catalog_emits() -> None:
    assert "GcDrainCutoffDays" in CATALOG_METRICS


def _alarm_names() -> list[str]:
    names = re.findall(r'^\s*alarm_name\s*=\s*"([^"]+)"', _TF.read_text(encoding="utf-8"), re.MULTILINE)
    assert names
    return names


def test_every_alarm_name_is_one_the_apply_role_may_write() -> None:
    assert [name for name in _alarm_names() if not name.startswith("ducklake-")] == []


def test_alarm_descriptions_state_no_threshold() -> None:
    descriptions = re.findall(r'^\s*alarm_description\s*=\s*"([^"]+)"', _TF.read_text(encoding="utf-8"), re.MULTILINE)
    assert len(descriptions) == len(_alarm_names())
    assert [d for d in descriptions if _THRESHOLD_SHAPE_RE.search(d)] == []


def test_the_contract_names_every_alarm() -> None:
    invariants = " ".join(yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))["audit_invariants"])
    assert [name for name in _alarm_names() if name not in invariants] == []


_FAILURE_RED: list[tuple[Callable[[str], str], str]] = [
    (lambda b: b.replace('"Errors"', '"Invocations"'), "m1.metric_name"),
    (lambda b: b.replace('"AsyncEventsDropped"', '"Throttles"'), "m2.metric_name"),
    (lambda b: b.replace("FILL(m2, 0)", "m2"), "expression"),
    (lambda b: b.replace("aws_lambda_function.ducklake_maintenance.", "aws_lambda_function.other."), "m1.FunctionName"),
    (lambda b: b.replace("threshold           = 0", "threshold           = 1"), "threshold"),
    (lambda b: b.replace("ok_actions    = [aws_sns_topic.alerts.arn]", "ok_actions    = []"), "ok_actions"),
    (lambda b: b.replace("alarm_actions = [aws_sns_topic.alerts.arn]", "alarm_actions = []"), "alarm_actions"),
]


@pytest.mark.parametrize(("mutate", "defect"), _FAILURE_RED, ids=[defect for _, defect in _FAILURE_RED])
def test_a_changed_failure_alarm_is_red(mutate: Callable[[str], str], defect: str) -> None:
    assert defect in failure_defects(mutate(_block(_FAILURES)))


_STUCK_RED: list[tuple[Callable[[str], str], str]] = [
    (lambda b: b.replace('"GcDrainCutoffDays"', '"GcDeferredFiles"'), "metric_name"),
    (lambda b: b.replace('"LessThanThreshold"', '"LessThanOrEqualToThreshold"'), "comparison_operator"),
    (lambda b: b.replace('"Minimum"', '"Maximum"'), "statistic"),
    (lambda b: b.replace("local.ducklake_telemetry_prod_meta_schema", '"ducklake_ops"'), "dimensions"),
    (lambda b: b.replace("MetaSchema", "Other"), "dimensions"),
    (lambda b: b.replace("ok_actions    = [aws_sns_topic.alerts.arn]", "ok_actions    = []"), "ok_actions"),
]


@pytest.mark.parametrize(("mutate", "defect"), _STUCK_RED, ids=[f"{i}-{d}" for i, (_, d) in enumerate(_STUCK_RED)])
def test_a_changed_stuck_alarm_is_red(mutate: Callable[[str], str], defect: str) -> None:
    assert defect in stuck_defects(mutate(_block(_STUCK_TELEMETRY)), telemetry=True)


def test_an_ops_alarm_with_a_telemetry_dimension_is_red() -> None:
    assert "dimensions" in stuck_defects(_block(_STUCK_TELEMETRY), telemetry=False)
