"""Mirror test for scripts/checks/_enforces.py."""

from __future__ import annotations

from scripts.checks._enforces import Edges, declared, enforces


def test_decorator_records_ids_and_why_and_returns_the_same_function() -> None:
    def check(failed: list[str]) -> None: ...

    assert enforces("otl-167#c3", "otl-276", why="Keep it short.")(check) is check
    assert declared(check) == Edges(("otl-167#c3", "otl-276"), "Keep it short.")


def test_an_undeclared_function_reads_none_not_an_empty_declaration() -> None:
    def check(failed: list[str]) -> None: ...

    assert declared(check) is None
    assert declared(enforces(why="Stands on its own.")(check)) == Edges((), "Stands on its own.")


def test_why_line_names_the_decisions_only_when_there_are_some() -> None:
    assert Edges(("otl-1#c2", "otl-3"), "Because.").why_line("c") == "  WHY c (otl-1#c2, otl-3): Because."
    assert Edges((), "Because.").why_line("c") == "  WHY c: Because."
