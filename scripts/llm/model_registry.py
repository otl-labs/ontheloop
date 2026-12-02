"""Active LLM provider resolver.

Reads ``LLM_PROVIDER`` and falls back to Gemini. The retired executor's model-routing table (roles, effort bands, file
floors and escalation) went with the executor (rec-5868).
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

_VALID_PROVIDERS = frozenset(["gemini"])  # bedrock retired per CD.28
_DEFAULT_EXECUTOR_PROVIDER = "gemini"


def resolve_provider() -> str:
    """Return the active LLM provider.

    Reads the ``LLM_PROVIDER`` environment variable. Defaults to ``"gemini"``; Lambda handlers do not call this path.
    Falls back to the default if an unrecognised value is supplied.
    """
    raw = os.getenv("LLM_PROVIDER", _DEFAULT_EXECUTOR_PROVIDER)
    if raw not in _VALID_PROVIDERS:
        logger.warning(
            "model_registry: unknown provider %r in LLM_PROVIDER -- defaulting to %s",
            raw,
            _DEFAULT_EXECUTOR_PROVIDER,
        )
        return _DEFAULT_EXECUTOR_PROVIDER
    return raw
