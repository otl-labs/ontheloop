"""Filter-pattern, fixture and triage predicates for the platform-security-* detector (Decision 202).

Split from tests/checks/iam_tf/test_platform_role_iam_change_alarms.py to keep it under the 500-SLOC
limit (Decision 128). Each predicate returns a problem list, so the test's red cases drive the real
predicate. Denied IAM calls carry requestParameters null in CloudTrail, so the role-change filter
also matches the role named in errorMessage, and the fixture's denied events must carry that shape.
"""

from __future__ import annotations

import re

import yaml

from tests.checks.iam_tf._platform_security_hcl import _local_string

ALARMS = {
    "platform-security-platform-role-iam-change",
    "platform-security-denied-iam-write",
    "platform-security-detector-tamper",
    "platform-security-alerts-topic-change",
    "platform-security-iam-event-heartbeat",
    "platform-security-ducklake-api-change",
    "platform-security-agent-session-iam-change",
    "platform-security-telemetry-content-change",
    "platform-security-admin-role-assumed",
    "platform-security-signin-anomaly",
    "platform-security-policy-change",
    "platform-security-root-activity",
}
HEARTBEAT = "platform-security-iam-event-heartbeat"
_REGEX_ALLOWED = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:_#=@/;,-^$?[]{}|\\*+.")


def _role_regex_problems(pattern: str) -> list[str]:
    m = re.search(r"\$\.requestParameters\.roleName\s*=\s*%([^%]*)%", pattern)
    if m is None:
        return ["role-change filter lacks a regex roleName clause"]
    span = m.group(1)
    alts = span.split("|")
    if len(alts) != 2 or not all(re.fullmatch(r"\^(?:\[[A-Za-z]{2}\])+\$", a) for a in alts):
        return ["roleName regex is not two anchored character-class alternatives"]
    rx = re.compile(span)
    hits = ["PlatformDev", "platformdev", "PLATFORMDEV", "PlatformAdmin", "platformadmin", "pLaTfOrMaDmIn"]
    misses = ["agent-platform-github-ci-branch", "PlatformDevX", "xPlatformAdmin", "PlatformAdm"]
    return [f"roleName regex misses {n}" for n in hits if not rx.fullmatch(n)] + [
        f"roleName regex matches {n}" for n in misses if rx.fullmatch(n)
    ]


def _log_role_regex_problems(pattern: str) -> list[str]:
    m = re.search(r"\$\.requestParameters\.roleName\s*=\s*%([^%]*)%", pattern)
    if m is None:
        return ["ducklake-api filter lacks a regex roleName clause"]
    rx = re.compile(m.group(1))
    hits = ["ducklake-api-access-logs", "DUCKLAKE-API-ACCESS-LOGS", "DuckLake-Api-Access-Logs"]
    misses = [
        "ducklake-api-access-logs-x",
        "xducklake-api-access-logs",
        "agent-platform-ducklake-reader",
        "ducklake-api-access-log",
    ]
    return [f"log-role regex misses {n}" for n in hits if not rx.fullmatch(n)] + [
        f"log-role regex matches {n}" for n in misses if rx.fullmatch(n)
    ]


def _denied_message(resource: str) -> str:
    return (
        f"User: x is not authorized to perform: iam:TagRole on resource: {resource} because no identity-based policy allows it"
    )


def _denied_role_regex_problems(pattern: str) -> list[str]:
    """A denied call carries requestParameters null, so filter 1 must find the role in errorMessage."""
    m = re.search(r"\$\.errorMessage\s*=\s*%([^%]*)%", pattern)
    if m is None:
        return ["role-change filter lacks a regex errorMessage clause (denied calls carry requestParameters null)"]
    span = m.group(1)
    alts = span.split("|")
    if len(alts) != 2 or not all(re.fullmatch(r"role\.(?:\[[A-Za-z]{2}\])+\\s", a) for a in alts):
        return ["errorMessage regex is not two role.<character classes>\\s alternatives"]
    rx = re.compile(span)
    hits = ["role platformadmin", "role PlatformDev", "arn:aws:iam::ACCOUNT:role/PlatformAdmin", "role pLaTfOrMdEv"]
    misses = ["role platformadminx", "role agent-platform-github-ci-branch", "role xPlatformDev", "role PlatformAdm"]
    return [f"errorMessage regex misses {r}" for r in hits if not rx.search(_denied_message(r))] + [
        f"errorMessage regex matches {r}" for r in misses if rx.search(_denied_message(r))
    ]


_SESSION = "platform-security-agent-session-iam-change"
_CONTENT = "platform-security-telemetry-content-change"


def _content_regex_problems(pattern: str) -> list[str]:
    """Decision 270 cl.3: the content filter names the telemetry-content-* roles in any case, allowed or denied."""
    role = re.search(r"\$\.requestParameters\.roleName\s*=\s*%([^%]*)%", pattern)
    denied = re.search(r"\$\.errorMessage\s*=\s*%([^%]*)%", pattern)
    if role is None or denied is None:
        return ["content filter lacks a regex roleName or errorMessage clause"]
    hits = ["telemetry-content-reader", "TELEMETRY-CONTENT-DEPLOY", "Telemetry-Content-Reader"]
    misses = ["agent-platform-telemetry-content-reader", "telemetry-contents", "telemetry-reader"]
    problems = [f"content role regex misses {n}" for n in hits if not re.search(role.group(1), n)]
    problems += [f"content role regex matches {n}" for n in misses if re.search(role.group(1), n)]
    rx = re.compile(denied.group(1))
    problems += [f"content errorMessage regex misses {n}" for n in hits if not rx.search(_denied_message(f"role {n}"))]
    return problems + [f"content errorMessage regex matches {n}" for n in misses if rx.search(_denied_message(f"role {n}"))]


def _session_user_regex_problems(pattern: str) -> list[str]:
    m = re.search(r"\$\.requestParameters\.userName\s*=\s*%([^%]*)%", pattern)
    if m is None:
        return ["agent-session filter lacks a regex userName clause"]
    rx = re.compile(m.group(1))
    hits = ["agent-platform-session", "AGENT-PLATFORM-SESSION", "Agent-Platform-Session"]
    misses = ["agent-platform-session-x", "xagent-platform-session", "agent-service-account", "agent-platform-sessio"]
    return [f"user regex misses {n}" for n in hits if not rx.fullmatch(n)] + [
        f"user regex matches {n}" for n in misses if rx.fullmatch(n)
    ]


def _session_denied_regex_problems(pattern: str) -> list[str]:
    """A denied call carries requestParameters null, so the filter must find the user or policy in errorMessage."""
    m = re.search(r"\$\.errorMessage\s*=\s*%([^%]*)%", pattern)
    if m is None:
        return ["agent-session filter lacks a regex errorMessage clause (denied calls carry requestParameters null)"]
    rx = re.compile(m.group(1))
    hits = [
        "on resource: user agent-platform-session because",
        "User: arn:aws:iam::ACCOUNT:user/agent-platform-session is not authorized",
        "on resource: policy arn:aws:iam::ACCOUNT:policy/agent-platform-session-guard because",
        "on resource: arn:aws:iam::ACCOUNT:policy/agent-platform-session-boundary with an explicit deny",
    ]
    misses = [
        "User: arn:aws:iam::ACCOUNT:user/agent-platform-session-x is not authorized",
        "User: arn:aws:iam::ACCOUNT:user/agent-service-account is not authorized",
        "on resource: policy arn:aws:iam::ACCOUNT:policy/agent-platform-github-ci-apply-boundary because",
    ]
    return [f"session errorMessage regex misses {r}" for r in hits if not rx.search(_denied_message(r))] + [
        f"session errorMessage regex matches {r}" for r in misses if rx.search(_denied_message(r))
    ]


_POLICY = "platform-security-policy-change"
_POLICY_EVENTS = (
    "PutRolePolicy PutUserPolicy PutGroupPolicy AttachRolePolicy AttachUserPolicy AttachGroupPolicy AddUserToGroup "
    "CreateAccessKey CreateRole UpdateAssumeRolePolicy AttachPolicy DetachPolicy UpdatePolicy DisablePolicyType"
).split()

_REQUIRED_CLAUSES = {
    "platform-security-platform-role-iam-change": (
        '$.eventSource = "iam.amazonaws.com"',
        "$.readOnly IS FALSE",
        '"*:policy/agent-platform-github-ci-apply-boundary"',
        '"*:policy/agent-platform-github-ci-apply-role-boundary"',
        '"*:policy/platform-security-detector-admin"',
        '"CreatePolicyVersion"',
        '"SetDefaultPolicyVersion"',
        '"DeletePolicy"',
    ),
    "platform-security-denied-iam-write": (
        '$.eventSource = "iam.amazonaws.com"',
        "$.readOnly IS FALSE",
        '$.errorCode = "AccessDenied*"',
    ),
    "platform-security-detector-tamper": (
        '$.eventSource = "cloudtrail.amazonaws.com"',
        '$.requestParameters.roleName = "platform-security-*"',
        '$.requestParameters.logGroupName = "platform-security-*"',
        '$.eventName != "CreateLogStream"',
        '$.requestParameters.bucketName = "platform-security-trail-*"',
        '$.requestParameters.alarmName = "platform-security-*"',
        '"DeleteAlarms"',
        '"DisableAlarmActions"',
        '$.eventSource = "scheduler.amazonaws.com"',
    ),
    "platform-security-alerts-topic-change": (
        '$.eventSource = "sns.amazonaws.com"',
        '"*:agent-platform-alerts"',
        '"*:agent-platform-alerts:*"',
    ),
    "platform-security-ducklake-api-change": (
        '$.eventSource = "apigateway.amazonaws.com"',
        '($.eventSource = "lambda.amazonaws.com") && ($.readOnly IS FALSE)',
        '"AddPermission*"',
        '"RemovePermission*"',
        '"*ResourcePolicy*"',
        '$.errorCode = "AccessDenied*"',
        '$.requestParameters.functionName = "*agent-platform-ducklake-reader*"',
        '$.requestParameters.functionName = "*agent-platform-ducklake-writer*"',
        '$.requestParameters.functionName = "*agent-platform-ducklake-telemetry-*"',
    ),
    _SESSION: (
        '$.eventSource = "iam.amazonaws.com"',
        "$.readOnly IS FALSE",
        '"*:policy/agent-platform-session-*"',
    ),
    HEARTBEAT: ('$.eventSource = "iam.amazonaws.com"',),
    _CONTENT: (
        '($.eventSource = "lambda.amazonaws.com") && ($.readOnly IS FALSE)',
        '$.eventName != "Invoke"',
        '$.requestParameters.functionName = "*agent-platform-ducklake-telemetry-content*"',
        '$.errorMessage = "*agent-platform-ducklake-telemetry-content*"',
    ),
    "platform-security-admin-role-assumed": (
        '($.eventSource = "sts.amazonaws.com") && ($.eventName = "AssumeRole")',
        '$.requestParameters.roleArn = "*:role/OrganizationAdmin"',
        '($.eventSource = "signin.amazonaws.com") && ($.eventName = "SwitchRole")',
        '$.additionalEventData.SwitchTo = "*:role/OrganizationAdmin"',
    ),
    "platform-security-signin-anomaly": (
        '$.eventName = "ConsoleLogin"',
        '$.responseElements.ConsoleLogin = "Failure"',
        '$.additionalEventData.MFAUsed != "Yes"',
        '$.userIdentity.userName = "org-admin-operator"',
        "$.readOnly IS FALSE",
        '$.eventSource != "signin.amazonaws.com"',
        '$.eventName != "AssumeRole"',
    ),
    _POLICY: tuple(f'$.eventName = "{e}"' for e in _POLICY_EVENTS),
    "platform-security-root-activity": (
        '$.userIdentity.type = "Root"',
        "$.userIdentity.invokedBy NOT EXISTS",
        '$.eventType != "AwsServiceEvent"',
    ),
}


def pattern_problems(patterns: dict[str, str]) -> list[str]:
    problems = [f"filter set {sorted(patterns)} != alarm set"] if set(patterns) != ALARMS else []
    with_regex = 0
    for name, pattern in patterns.items():
        problems += [f"{name}: missing clause {c}" for c in _REQUIRED_CLAUSES.get(name, ()) if c not in pattern]
        if len(pattern) > 1024:
            problems.append(f"{name}: {len(pattern)} characters > 1024")
        if "${" in pattern or "%{" in pattern:
            problems.append(f"{name}: carries a template sequence")
        spans = re.findall(r"%([^%]*)%", pattern)
        with_regex += bool(spans)
        if len(spans) > 2:
            problems.append(f"{name}: {len(spans)} regex spans > 2")
        problems += [f"{name}: regex uses {sorted(set(s) - _REGEX_ALLOWED)}" for s in spans if set(s) - _REGEX_ALLOWED]
    if with_regex > 7:
        problems.append(f"{with_regex} patterns carry a regex (> 7)")
    role = patterns.get("platform-security-platform-role-iam-change", "")
    problems += _role_regex_problems(role)
    problems += _denied_role_regex_problems(role)
    problems += _log_role_regex_problems(patterns.get("platform-security-ducklake-api-change", ""))
    problems += _session_user_regex_problems(patterns.get(_SESSION, ""))
    problems += _session_denied_regex_problems(patterns.get(_SESSION, ""))
    problems += _content_regex_problems(patterns.get(_CONTENT, ""))
    if "userIdentity" in patterns.get(_CONTENT, ""):
        problems.append("content filter conditions on the actor (Decision 202 cl.6: never filtered by actor)")
    policy = patterns.get(_POLICY, "")
    if sorted(re.findall(r'eventName = "(\w+)"', policy)) != sorted(_POLICY_EVENTS):
        problems.append("policy-change filter does not name exactly its fourteen events")
    if any(c in policy for c in ("userIdentity", "errorCode", "requestParameters", "readOnly")):
        problems.append("policy-change filter carries an actor, error, parameter or read clause")
    if "errorCode" in patterns.get("platform-security-admin-role-assumed", ""):
        problems.append("role-assumed filter conditions on errorCode")
    if "errorCode" in role:
        problems.append("role-change filter conditions on errorCode (denied attempts must match)")
    if set(re.findall(r"\$\.([\w.]+)", patterns.get(HEARTBEAT, ""))) != {"eventSource"}:
        problems.append("heartbeat is not a bare iam eventSource match")
    return problems


_TRIAGE_FIELDS = (
    "eventTime",
    "userIdentity.arn",
    "eventName",
    "requestParameters.roleName",
    "errorCode",
    "errorMessage",
    "eventID",
)


def triage_problems(alarms_text: str) -> list[str]:
    """Every alarm email's Insights query must show the target role -- in errorMessage for a denied call."""
    triage = _local_string(alarms_text, "platform_security_alarm_triage") or ""
    m = re.search(r"fields ([^|]+)\|", triage)
    fields = {f.strip() for f in m.group(1).split(",")} if m else set()
    return [f"triage query lacks field {f}" for f in _TRIAGE_FIELDS if f not in fields]


def fixture_problems(fixture_text: str, filter_names: set[str]) -> list[str]:
    problems = ["fixture carries a twelve-digit number"] if re.search(r"\d{12}", fixture_text) else []
    events = (yaml.safe_load(fixture_text) or {}).get("events") or []
    named = {n for e in events for n in e.get("must_match") or []}
    problems += [f"fixture never names {n}" for n in sorted(filter_names - named)]
    problems += [f"fixture names unknown filter {n}" for n in sorted(named - filter_names)]
    problems += [f"fixture event {e.get('name')} lacks an event body" for e in events if not isinstance(e.get("event"), dict)]
    for e in events:
        body = e.get("event") if isinstance(e.get("event"), dict) else {}
        if str(body.get("errorCode", "")).startswith("AccessDenied") and (
            body.get("requestParameters") is not None or "on resource: " not in str(body.get("errorMessage", ""))
        ):
            problems.append(
                f"fixture event {e.get('name')} is denied but not CloudTrail's denied shape "
                "(requestParameters null, errorMessage naming the resource)"
            )
    return problems
