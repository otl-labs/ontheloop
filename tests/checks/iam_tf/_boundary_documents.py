"""Reads a `name = jsonencode({...})` policy literal out of Terraform text, for the permissions-boundary tests.

A small literal-object parser: comments, strings with ${...} interpolation, lists and objects.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from scripts.settings import load

_ROOT = Path(__file__).resolve().parents[3]
_ACCOUNT = "".join(["1234", "5678", "9012"])
_REGION = load(_ROOT, env={}).get("clouds.aws.region").value
_FUNCTION = "agent-platform-ducklake-telemetry-content"


class _Hcl:
    """Parse one `name = jsonencode({...})` literal into Python values; unresolved expressions stay strings."""

    def __init__(self, text: str, env: dict[str, str]) -> None:
        self.s, self.i, self.env = text, 0, env

    def _ws(self) -> None:
        s = self.s
        while self.i < len(s):
            if s[self.i] in " \t\r\n,":
                self.i += 1
            elif s[self.i] == "#" or s.startswith("//", self.i):
                while self.i < len(s) and s[self.i] != "\n":
                    self.i += 1
            else:
                return

    def _string(self) -> str:
        s, out = self.s, []
        self.i += 1
        while s[self.i] != '"':
            if s[self.i] == "\\":
                out.append(s[self.i + 1])
                self.i += 2
            elif s.startswith("${", self.i):
                end = s.index("}", self.i)
                out.append(self.env.get(s[self.i + 2 : end].strip(), s[self.i : end + 1]))
                self.i = end + 1
            else:
                out.append(s[self.i])
                self.i += 1
        self.i += 1
        return "".join(out)

    def value(self) -> Any:
        self._ws()
        c = self.s[self.i]
        if c == '"':
            return self._string()
        if c == "[":
            self.i += 1
            items: list[Any] = []
            while self._ws() or self.s[self.i] != "]":
                items.append(self.value())
            self.i += 1
            return items
        if c == "{":
            self.i += 1
            obj: dict[str, Any] = {}
            while self._ws() or self.s[self.i] != "}":
                if self.s[self.i] == '"':
                    key = self._string()
                else:
                    key = re.match(r"[\w.:-]+", self.s[self.i :]).group(0)  # type: ignore[union-attr]
                    self.i += len(key)
                self._ws()
                assert self.s[self.i] == "=", self.s[self.i : self.i + 40]
                self.i += 1
                obj[key] = self.value()
            self.i += 1
            return obj
        m = re.match(r"[^\s,\]\}]+", self.s[self.i :])
        assert m is not None
        self.i += len(m.group(0))
        token = m.group(0)
        return {"true": True, "false": False}.get(token, self.env.get(token, token))


def _local_json(text: str, name: str, env: dict[str, str]) -> dict[str, Any]:
    head = re.search(rf"^\s*{name}\s*=\s*jsonencode\(", text, re.M)
    assert head is not None, name
    parser = _Hcl(text, env)
    parser.i = head.end()
    value = parser.value()
    assert isinstance(value, dict)
    return value


def _env(sit: bool = False) -> dict[str, str]:
    suffix = "-sit" if sit else ""
    return {
        "var.account_id": _ACCOUNT,
        "var.aws_region": _REGION,
        "local.data_lake_bucket_arn": f"arn:aws:s3:::agent-platform-data-lake{suffix}",
        "local.data_lake_bucket_name": f"agent-platform-data-lake{suffix}",
        "local.ducklake_telemetry_content_function": _FUNCTION,
        "local.telemetry_content_data_prefix": "ducklake-telemetry",
        "local.telemetry_content_blob_prefix": "telemetry-blobs/ducklake_telemetry",
    }


def _minified(doc: dict[str, Any]) -> int:
    return len(json.dumps(doc, separators=(",", ":")))


def _statements(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["Sid"]: s for s in doc["Statement"] if "Sid" in s}
