"""Best-effort cause lookup for a failed DuckLake REST API answer (rec-6277, Decision 256 Update).

When the API's answer was not typed by the Lambda (a gateway 500 or an unmapped error), API Gateway's own access log
line for that request holds the exact cause. The request id API Gateway returns on every answer finds the line.

Reached only through ducklake_reader_retry.api_explainer with the execute-api transport adapter's own session. This
module imports no vendor SDK (Decision 293 cl.2): the logs client comes from the session passed in, and the AWS error
code is read from the exception's response attribute. Never reports the caller field, an AWS error message, an ARN or
an account id (Decision 290 cl.2).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

LOG_GROUP = "/aws/apigateway/agent-platform-ducklake-api"
REQUEST_ID_HEADER = "x-amzn-RequestId"

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_STATUS_RE = re.compile(r"^[0-9]{3}$")
_INTEGRATION_STATUS_RE = re.compile(r"^(?:[0-9]{3}|-)$")
_ERROR_TYPE_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_PATH_RE = re.compile(r"^[A-Za-z0-9_/{}.\-]{1,100}$")
_REDACT_RES = (
    re.compile(r"arn:\S+"),
    re.compile(r"https?://\S+"),
    re.compile(r"\b[a-z0-9]{8,12}\.execute-api\.\S+"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\d{12}"),
)
_MAX_ERROR_CHARS = 200
_WINDOW_S = 60
_POLL_S = 3.0
_DEADLINE_S = 20.0
_THROTTLE_LABEL = "Lambda throttled: reserved concurrency busy"


def _redact(text: str) -> str:
    for pattern in _REDACT_RES:
        text = pattern.sub("[redacted]", text)
    return text[:_MAX_ERROR_CHARS]


def _checked(value: Any, shape: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and shape.match(value) else None


def _describe(line: dict[str, Any]) -> str:
    parts = []
    for key, shape in (
        ("status", _STATUS_RE),
        ("errorType", _ERROR_TYPE_RE),
        ("integrationStatus", _INTEGRATION_STATUS_RE),
        ("resourcePath", _PATH_RE),
    ):
        value = _checked(line.get(key), shape)
        if value is not None:
            parts.append(f"{key}={value}")
    error = line.get("integrationError")
    if isinstance(error, str) and error and error != "-":
        parts.append(f"integrationError={_redact(error)}")
    text = "API access log: " + ", ".join(parts)
    if _checked(line.get("integrationStatus"), _INTEGRATION_STATUS_RE) == "429":
        text += f" ({_THROTTLE_LABEL})"
    return text


def _error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    code = error.get("Code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and _ERROR_TYPE_RE.match(code) else ""


def _newest_line(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    for event in sorted(events, key=lambda e: e.get("timestamp", 0), reverse=True):
        try:
            parsed = json.loads(event.get("message", ""))
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def explainer(region: str, session: Any) -> Callable[[list[str], float], str]:
    """Return explain(request_ids, started) -> one-line cause, strictly best-effort (never raises)."""

    def explain(request_ids: list[str], started: float) -> str:
        ids = sorted({i for i in request_ids if isinstance(i, str) and _UUID_RE.match(i)})
        if not ids:
            return "API access log lookup skipped: no request id"
        try:
            logs = session.client("logs", region_name=region)
            pattern = "{ " + " || ".join(f'($.requestId = "{i}")' for i in ids) + " }"
            window = {
                "startTime": int((started - _WINDOW_S) * 1000),
                "endTime": int((time.time() + _WINDOW_S) * 1000),
            }
            deadline = time.monotonic() + _DEADLINE_S
            while True:
                events: list[dict[str, Any]] = []
                token: str | None = None
                while True:
                    kwargs: dict[str, Any] = {"logGroupName": LOG_GROUP, "filterPattern": pattern, **window}
                    if token:
                        kwargs["nextToken"] = token
                    page = logs.filter_log_events(**kwargs)
                    events.extend(page.get("events", []))
                    token = page.get("nextToken")
                    if not token or time.monotonic() >= deadline:
                        break
                line = _newest_line(events)
                if line is not None:
                    return _describe(line)
                if time.monotonic() + _POLL_S >= deadline:
                    break
                time.sleep(_POLL_S)
            return f"API access log: no line yet for request id(s) {', '.join(ids)} (delivery lag; look up later)"
        except Exception as exc:  # noqa: BLE001 -- best-effort: the original failure must always surface
            code = _error_code(exc)
            return f"API access log lookup failed: {type(exc).__name__} {code}".rstrip()

    return explain
