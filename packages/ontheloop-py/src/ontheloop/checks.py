"""What a project's checks are written with, and the engine that finds, runs and accounts for them.

A project lists each check with an ``Entry`` and registers it; this module holds no list of its own. An entry names the
module that defines a check, so listing a check never imports it, and the function is looked up again on every ``resolve``,
so a test may patch it where it is defined.

A check's body declares what it examined with ``examined(count, unit=...)``, or that it could not run with
``skipped(reason)``. The declaration waits in a slot that ``outcome_scope`` resets on entry and the caller reads with
``pop_declaration`` right after the scope exits. Checks run one after another, never at the same time, so one slot is
enough and the channel is deliberately not reentrant.

Only the names in ``__all__`` are public. The rest is the side that runs checks, and may change until a runner ships.
"""

from __future__ import annotations

import contextlib
import importlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["Check", "Entry", "examined", "failure_detail", "register", "skipped"]

STATUS_VOCABULARY: frozenset[str] = frozenset({"failed", "skipped", "vacuous", "enforced", "undeclared"})


@dataclass(frozen=True)
class Declaration:
    """One examined() or skipped() call's payload. `kind` is "examined" or "skipped"."""

    kind: str
    count: int | None = None
    unit: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CheckOutcome:
    """One row of a run's evidence: one per check run, plus one per scaffold step that opens an outcome_scope."""

    check: str
    kind: str
    status: str
    examined_count: int | None = None
    examined_unit: str | None = None
    skipped_reason: str | None = None


_declaration: Declaration | None = None
_failure_detail: list[str] | None = None


def examined(count: int, *, unit: str = "items") -> None:
    """Declare that the running check examined `count` items of `unit`.

    A count of 0 declares an empty domain (status "vacuous"). A count above 0 declares a real examination (status
    "enforced", unless the check also adds to `failed`, which always wins as "failed").
    """
    global _declaration
    _declaration = Declaration(kind="examined", count=count, unit=unit)


def skipped(reason: str) -> None:
    """Declare that the running check could not examine its input: unavailable, never merely empty."""
    global _declaration
    _declaration = Declaration(kind="skipped", reason=reason)


def failure_detail(items: list[str]) -> None:
    """Declare what failed, one item each (a file path, a row), beside the label the check adds to `failed`."""
    global _failure_detail
    _failure_detail = list(items)


@contextlib.contextmanager
def outcome_scope(name: str, kind: str = "check") -> Iterator[None]:
    """Reset both slots for one check's or scaffold's body. `name` and `kind` only make the call site readable."""
    global _declaration, _failure_detail
    _declaration = None
    _failure_detail = None
    yield


def pop_declaration() -> Declaration | None:
    """Read and clear the declaration slot."""
    global _declaration
    declaration, _declaration = _declaration, None
    return declaration


def pop_failure_detail() -> list[str] | None:
    """Read and clear the failure-detail slot."""
    global _failure_detail
    detail, _failure_detail = _failure_detail, None
    return detail


def derive_status(declaration: Declaration | None, appended_to_failed: bool) -> str:
    """The only place a status is derived: a failure always wins, and no declaration at all is "undeclared"."""
    if appended_to_failed:
        return "failed"
    if declaration is None:
        return "undeclared"
    if declaration.kind == "skipped":
        return "skipped"
    return "vacuous" if declaration.count == 0 else "enforced"


def build_outcome(name: str, kind: str, declaration: Declaration | None, appended_to_failed: bool) -> CheckOutcome:
    status = derive_status(declaration, appended_to_failed)
    if declaration is not None and declaration.kind == "examined":
        return CheckOutcome(
            check=name, kind=kind, status=status, examined_count=declaration.count, examined_unit=declaration.unit
        )
    if declaration is not None and declaration.kind == "skipped":
        return CheckOutcome(check=name, kind=kind, status=status, skipped_reason=declaration.reason)
    return CheckOutcome(check=name, kind=kind, status=status)


@dataclass(frozen=True)
class Check:
    """A registered check. A project that records more about its checks subclasses this."""

    name: str


@dataclass(frozen=True)
class Entry:
    """Where one check is: `module` defines it and `name` is the function in it; `attr` is left out and reads as `name`."""

    name: str
    module: str
    attr: str = ""

    def __post_init__(self) -> None:
        if not self.attr:
            object.__setattr__(self, "attr", self.name)


class UnknownCheckError(KeyError):
    """The project's entries hold no check of that name."""


_registered: dict[str, Check] = {}


def record[F: Callable[..., Any]](check: Check) -> Callable[[F], F]:
    """Decorator that registers `check` when the module that defines the decorated function is imported."""

    def _decorate(function: F) -> F:
        _registered[check.name] = check
        return function

    return _decorate


def register[F: Callable[..., Any]](name: str) -> Callable[[F], F]:
    """Decorator that registers a check function under `name`, normally the function's own name."""
    return record(Check(name))


def get_check(name: str) -> Check:
    return _registered[name]


def resolve(entries: Mapping[str, Entry], name: str) -> Callable[..., None]:
    """Import the module that defines check `name` and return the function, looked up afresh on every call."""
    entry = entries.get(name)
    if entry is None:
        raise UnknownCheckError(f"no entry for check {name!r}")
    return getattr(importlib.import_module(entry.module), entry.attr)


def load_checks(entries: Iterable[Entry]) -> dict[str, Check]:
    """Import every module `entries` names, so that each check registers itself, and return all registered checks."""
    for entry in entries:
        importlib.import_module(entry.module)
    return dict(_registered)
