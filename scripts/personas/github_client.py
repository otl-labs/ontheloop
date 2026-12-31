"""The one stdlib GitHub client of the verdict chain. The posting step loads it, so it imports nothing of this repository."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

API = "https://api.github.com"
OVERRIDE_WORKFLOW = ".github/workflows/persona-verdict-override.yml"
READ_TRIES = 3
RETRY_WITHIN = 30.0
FAILED_READS: list[str] = []


def request(
    method: str, url: str, token: str | None, body: Any = None, accept: str = "application/vnd.github+json"
) -> tuple[int, bytes]:
    """GitHub's answer; a read that ends in neither 200 nor 404 is also kept in FAILED_READS, for a caller that needs all."""
    status = 0
    try:
        status, raw = _answer(method, url, token, body, accept)
        return status, raw
    finally:
        if method == "GET" and status not in (200, 404):
            FAILED_READS.append(url)


def get_json(path: str, token: str | None, ask: Callable[..., tuple[int, bytes]] | None = None) -> Any:
    status, raw = (ask or request)("GET", path, token)
    if status != 200:
        raise RuntimeError(f"GET {path} returned {status}")
    return json.loads(raw)


def raw_text(
    repo: str, path: str, ref: str, token: str | None, ask: Callable[..., tuple[int, bytes]] | None = None
) -> str | None:
    """A file's text at ref, or None when it cannot be read."""
    url = f"/repos/{repo}/contents/{urllib.parse.quote(path)}?ref={ref}"
    status, raw = (ask or request)("GET", url, token, accept="application/vnd.github.raw+json")
    try:
        return raw.decode("utf-8") if status == 200 else None
    except UnicodeDecodeError:
        return None


def _answer(method: str, url: str, token: str | None, body: Any, accept: str) -> tuple[int, bytes]:
    """A read is tried again only while it fails fast, so a caller's own retry loop still ends within its job."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "persona-verdict"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url if url.startswith("https://") else API + url, data=data, headers=headers, method=method)
    tries, started = READ_TRIES if method == "GET" else 1, time.monotonic()
    for left in range(tries - 1, -1, -1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed https host
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or not left or time.monotonic() - started > RETRY_WITHIN:
                return exc.code, exc.read()
        except OSError:
            if not left or time.monotonic() - started > RETRY_WITHIN:
                raise
        time.sleep(tries - left)
    raise AssertionError("unreachable")
