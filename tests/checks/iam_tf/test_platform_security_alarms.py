"""rec-7722: the organization root's detectors also alarm from the platform-security trail's log group.

Four pairs are copies of terraform/organization/trail.tf's patterns, byte for byte, while both trails run. The fifth
(detector-tamper) is held by the two pairs that already watch this trail's own resources. Every predicate returns a
problem list, so each red case drives the real predicate.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tests.checks.iam_tf._platform_security_hcl import _attr, _local_map, _resource_body

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ALARMS_TF = _REPO_ROOT / "terraform" / "bootstrap" / "platform_security_alarms.tf"
_ORG_TF = _REPO_ROOT / "terraform" / "organization" / "trail.tf"
_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "platform_security_filter_events.yaml"
_ORG_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "organization_security_filter_events.json"
_FOREIGN_PREFIXES = ("agent-platform-", "ducklake-")
_COPIED = ("admin-role-assumed", "signin-anomaly", "policy-change", "root-activity")
_HELD = {
    "platform-security-detector-tamper": (
        '($.eventSource = "cloudtrail.amazonaws.com") && ($.readOnly IS FALSE)',
        '$.requestParameters.bucketName = "platform-security-trail-*"',
        '$.requestParameters.logGroupName = "platform-security-*"',
        '($.eventName = "PutMetricAlarm") && ($.requestParameters.alarmName = "platform-security-*")',
        '($.eventName = "DeleteAlarms") || ($.eventName = "DisableAlarmActions")',
    ),
    "platform-security-alerts-topic-change": (
        '$.requestParameters.topicArn = "*:agent-platform-alerts"',
        '$.requestParameters.subscriptionArn = "*:agent-platform-alerts:*"',
    ),
}


def copied_detector_problems(alarms_text: str, org_text: str) -> list[str]:
    ours = _local_map(alarms_text, "platform_security_filter_patterns")
    theirs = _local_map(org_text, "org_security_filter_patterns")
    problems = []
    for suffix in _COPIED:
        name = f"platform-security-{suffix}"
        source = theirs.get(f"agent-platform-org-security-{suffix}")
        if source is None or ours.get(name) != source:
            problems.append(f"{name}: pattern is not the organization root's")
        body = _resource_body(alarms_text, "aws_cloudwatch_metric_alarm", name.replace("-", "_")) or ""
        if _attr(body, "alarm_name") != f'"{name}"' or _attr(body, "namespace") != '"PlatformSecurity"':
            problems.append(f"{name}: no alarm of that name in PlatformSecurity")
    log_filter = _resource_body(alarms_text, "aws_cloudwatch_log_metric_filter", "platform_security") or ""
    if _attr(log_filter, "log_group_name") != "aws_cloudwatch_log_group.platform_security_trail.name":
        problems.append("the filters do not sit on the platform-security trail's log group")
    return problems


def held_tamper_problems(alarms_text: str) -> list[str]:
    ours = _local_map(alarms_text, "platform_security_filter_patterns")
    return [f"{n}: missing {c}" for n, clauses in _HELD.items() for c in clauses if c not in ours.get(n, "")]


def foreign_name_problems(alarms_text: str) -> list[str]:
    names = list(_local_map(alarms_text, "platform_security_filter_patterns"))
    names += re.findall(r'alarm_name\s*=\s*"([^"]+)"', alarms_text)
    return [f"{n}: a name the CI apply role can delete" for n in names if n.startswith(_FOREIGN_PREFIXES)]


def shared_event_problems(events: list[dict], org_events: list[dict]) -> list[str]:
    org_by_name = {e["name"]: e for e in org_events}
    problems = []
    for event in events:
        source = org_by_name.get(event["name"])
        if source is None:
            continue
        ours = {s for s in _COPIED if f"platform-security-{s}" in event["must_match"]}
        theirs = {s for s in _COPIED if f"agent-platform-org-security-{s}" in source["must_match"]}
        if ours != theirs or event["event"] != source["event"]:
            problems.append(f"{event['name']}: disagrees with the organization fixture")
    return problems


def _events() -> list[dict]:
    return yaml.safe_load(_FIXTURE.read_text(encoding="utf-8"))["events"]


def _org_events() -> list[dict]:
    return json.loads(_ORG_FIXTURE.read_text(encoding="utf-8"))["events"]


def test_five_org_detectors_sit_on_the_platform_security_log_group() -> None:
    alarms_text = _ALARMS_TF.read_text(encoding="utf-8")
    org_text = _ORG_TF.read_text(encoding="utf-8")
    assert copied_detector_problems(alarms_text, org_text) == [], (
        "make both copies identical; rec-7723 removes this comparison"
    )
    assert held_tamper_problems(alarms_text) == []
    assert foreign_name_problems(alarms_text) == []
    assert shared_event_problems(_events(), _org_events()) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('MFAUsed != \\"Yes\\"', 'MFAUsed = \\"No\\"'),
        ('"platform-security-root-activity"', '"agent-platform-root-activity"'),
        ("aws_cloudwatch_log_group.platform_security_trail.name", "aws_cloudwatch_log_group.other.name"),
    ],
)
def test_copied_detector_red_cases(old: str, new: str) -> None:
    alarms_text = _ALARMS_TF.read_text(encoding="utf-8")
    assert old in alarms_text
    assert copied_detector_problems(alarms_text.replace(old, new), _ORG_TF.read_text(encoding="utf-8"))


def test_held_tamper_red_case() -> None:
    alarms_text = _ALARMS_TF.read_text(encoding="utf-8")
    assert held_tamper_problems(alarms_text.replace("platform-security-trail-*", "other-trail-*"))


def test_foreign_name_red_case() -> None:
    alarms_text = _ALARMS_TF.read_text(encoding="utf-8")
    assert foreign_name_problems(alarms_text.replace('"platform-security-root-activity"', '"ducklake-root-activity"'))


def test_shared_event_red_case() -> None:
    events = _events()
    next(e for e in events if e["name"] == "switchrole-to-organizationadmin")["must_match"] = []
    assert shared_event_problems(events, _org_events())
