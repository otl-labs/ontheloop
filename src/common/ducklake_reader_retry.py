"""Busy classification, schedule and request loop for the DuckLake reader client (rec-5913).

Kept out of ducklake_reader_client.py (SLOC budget, Decision 128). This module never imports the client: the client
passes the request callable and an error factory in. requests is imported inside functions only.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import Any

BUSY_MAX_ATTEMPTS = 6
_GATEWAY_DEFAULT_BODY = {"message": "Internal server error"}


def is_busy(status: int, body: dict[str, Any] | None) -> bool:
    """429, or API Gateway's own default 500 (a Lambda concurrency throttle); never the reader's own typed 500."""
    return status == 429 or (status == 500 and body == _GATEWAY_DEFAULT_BODY)


def busy_delay(attempt: int, rng: Any = random) -> float:
    """Jittered sleep before retry number *attempt* (zero-based, 0-4): min(30, 2 ** attempt) x U(0.5, 1.0)."""
    return min(30, 2**attempt) * rng.uniform(0.5, 1.0)


def retryable_connection_error(exc: BaseException) -> bool:
    """A dropped connection (incl. ConnectTimeout) is safe to repeat for an idempotent read; SSL and read timeouts are not."""
    import requests  # noqa: PLC0415

    return isinstance(exc, requests.exceptions.ConnectionError) and not isinstance(exc, requests.exceptions.SSLError)


def api_explainer(service: str, region: str, session: Any) -> Callable[[list[str], float], str] | None:
    """The access-log cause lookup for the execute-api route; None for a Function URL (CI makes no lookup)."""
    if service != "execute-api":
        return None
    from src.common.ducklake_api_cause import explainer  # noqa: PLC0415 -- bundled where the module may be absent

    return explainer(region, session)


def post_with_retries(
    send: Callable[[], Any],
    *,
    action: Any,
    verb: Any,
    parse_error: Callable[[str], dict[str, Any] | None],
    fail: Callable[[str, int, str, dict[str, Any] | None], Exception],
    log: logging.Logger,
    transient_status: frozenset[int],
    transient_backoff: tuple[float, ...],
    deadline_error_type: str,
    explain: Callable[[list[str], float], str] | None = None,
) -> dict[str, Any]:
    """Run *send* until a 200 (its parsed JSON is returned) or a terminal answer, raising fail(kind, status, text, body).

    kind is one of too_large (413), deadline (typed 504), busy (budget spent on 429 or the gateway default 500) or
    error. The transient (502/503/504) and busy budgets are independent. A spent connection budget re-raises the
    original ConnectionError unchanged (Decision 155 cl.2). With *explain*, a final answer the Lambda did not type (no
    error_type in its body) gets "; <cause>" from the API access log appended and exc.api_cause set (rec-6277).
    """
    transient = busy = 0
    started = time.time()
    request_ids: list[str] = []

    def final(kind: str, status: int, text: str, body: dict[str, Any] | None) -> Exception:
        exc = fail(kind, status, text, body)
        if explain is not None and request_ids and not (body or {}).get("error_type"):
            cause = explain(request_ids, started)
            exc.args = (f"{exc.args[0] if exc.args else ''}; {cause}",)
            exc.api_cause = cause  # type: ignore[attr-defined]
        return exc

    while True:
        try:
            resp = send()
        except Exception as exc:  # noqa: BLE001 -- re-raised unless a retryable dropped connection with budget left
            if not retryable_connection_error(exc) or busy >= BUSY_MAX_ATTEMPTS - 1:
                raise
            log.warning(
                "ducklake_reader %r verb %r reader connection dropped (attempt %d/%d): %s",
                action, verb, busy + 1, BUSY_MAX_ATTEMPTS, exc,
            )  # fmt: skip
            time.sleep(busy_delay(busy))
            busy += 1
            continue
        if resp.status_code == 200:
            return resp.json()
        if explain is not None:
            from src.common.ducklake_api_cause import REQUEST_ID_HEADER  # noqa: PLC0415

            if rid := getattr(resp, "headers", {}).get(REQUEST_ID_HEADER):
                request_ids.append(rid)
        status, text = resp.status_code, resp.text
        body = parse_error(text)
        if status == 413:
            raise fail("too_large", status, text, body)
        if status == 504 and (body or {}).get("error_type") == deadline_error_type:
            raise fail("deadline", status, text, body)
        if is_busy(status, body):
            if busy >= BUSY_MAX_ATTEMPTS - 1:
                raise final("busy", status, text, body)
            log.warning(
                "ducklake_reader %r verb %r reader busy HTTP %d (attempt %d/%d) -- retrying with jitter",
                action, verb, status, busy + 1, BUSY_MAX_ATTEMPTS,
            )  # fmt: skip
            time.sleep(busy_delay(busy))
            busy += 1
            continue
        if status in transient_status and transient < len(transient_backoff):
            log.warning(
                "ducklake_reader %r HTTP %d (attempt %d/%d) -- retrying after backoff",
                action, status, transient + 1, len(transient_backoff) + 1,
            )  # fmt: skip
            time.sleep(transient_backoff[transient])
            transient += 1
            continue
        raise final("error", status, text, body)
