"""Whether a listed rec's text holds a value that may not be public.

The rule: recommendation-relevance.yaml closing_list_kept_off.sensitive_values.
"""

from __future__ import annotations

from typing import Any

from scripts.closing_list import document
from src.sensitive_values import mask


def held(row: dict[str, Any]) -> list[str]:
    text = document.text_of(row)
    return ["its text holds a value that may not be public"] if mask(text, "read_masked").text != text else []
