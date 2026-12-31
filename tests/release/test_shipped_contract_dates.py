"""Which dates of a contract that ships are judged: those in a rule, however they are written, and no other (rec-7310)."""

from __future__ import annotations

import yaml

from scripts.checks.contracts import release_table
from scripts.release import shipped_contract as sc


def test_a_date_is_found_in_a_rule_and_nowhere_else() -> None:
    table = release_table.load()
    text = yaml.safe_dump({"audit_invariants": ["holds from 2026-10-15 on", "at 11:39"], "fields": {"a": "since 2026-10-15"}})
    assert sc.own_names(text, table) == ["audit_invariants.0 names a date (2026-10-15)"]


def test_a_yaml_date_outside_a_rule_is_not_judged() -> None:
    dates = "{since: 2026-10-09, 2026-10-10: [2026-10-11 11:00:00], notes: {audit_invariants: 2026-10-12}}\n"
    assert sc.own_names(dates, release_table.load()) == []


def test_a_date_with_letters_straight_after_it_is_found_in_a_rule() -> None:
    found = sc.own_names("audit_invariants: [holds 2026-10-09at noon]\n", release_table.load())
    assert found == ["audit_invariants.0 names a date (2026-10-09)"]
