"""The edge from a check to the decisions it enforces, declared beside its @registry.register.

@enforces("otl-167#c3", why="...") names the decisions whose supersession should switch the check off or change what
it requires; @enforces(why="...") states that the check enforces no decision and stands on its why. The why is one
sentence an adopter can act on, and dispatch prints it when the check fails. A check with no declaration is
undeclared, which is never read as enforcing nothing. Ids are validated by the membership check, never here, so an
import never fails on a bad id.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any, TypeVar

_ATTRIBUTE = "__decision_edges__"
_Fn = TypeVar("_Fn", bound=Callable[..., Any])


@dataclasses.dataclass(frozen=True)
class Edges:
    ids: tuple[str, ...]
    why: str

    def why_line(self, name: str) -> str:
        source = f" ({', '.join(self.ids)})" if self.ids else ""
        return f"  WHY {name}{source}: {self.why}"


def enforces(*ids: str, why: str) -> Callable[[_Fn], _Fn]:
    def _decorate(fn: _Fn) -> _Fn:
        setattr(fn, _ATTRIBUTE, Edges(ids, why))
        return fn

    return _decorate


def declared(fn: Any) -> Edges | None:
    found = getattr(fn, _ATTRIBUTE, None)
    return found if isinstance(found, Edges) else None
