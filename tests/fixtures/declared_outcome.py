"""What a registered check declared about its own run (Decision 170), read in one call."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from scripts.checks import registry


def declared(check: Callable[..., None], *args: Any, **kwargs: Any) -> tuple[str, int | str | None]:
    """Run the check on a fresh list and return ("examined", count) or ("skipped", reason); fails when it declared nothing."""
    with registry.outcome_scope("test"):
        check([], *args, **kwargs)
        declaration = registry.pop_declaration()
    assert declaration is not None, "the check declared no outcome"
    return declaration.kind, declaration.count if declaration.kind == "examined" else declaration.reason
