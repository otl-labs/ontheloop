"""Pure-helper tests for the implemented-plan weakening rules (rec-6291, rec-5463)."""

from __future__ import annotations

from scripts.checks.verification._implemented_plan_rules import failures

_PLAN = "docs/plans/PLAN-x.yaml"
_KEY = "[assertion-removed] tests/t.py::test_a"
_DONE = {"implementation_declared": True}


def _entry(disposition: str = "planned-change", cite: str = "acceptance_criteria[0]", key: str = _KEY) -> dict:
    return {"candidate": key, "disposition": disposition, "cite": cite}


def test_a_plan_without_the_flag_yields_nothing() -> None:
    entries = [_entry()]
    assert failures(_PLAN, None, entries, entries, [_KEY], True) == []
    assert failures(_PLAN, {}, entries, entries, [_KEY], True) == []
    assert failures(_PLAN, {"implementation_declared": False}, entries, [_entry(key="k")], [], True) == []


def test_a_truthy_non_boolean_flag_counts_as_implemented() -> None:
    entries = [_entry()]
    for flag in ("true", 1, "no"):
        out = failures(_PLAN, {"implementation_declared": flag}, entries, entries, [_KEY], False)
        assert len(out) == 1


def test_rule_a_fails_an_unchanged_base_entry_naming_a_candidate() -> None:
    out = failures(_PLAN, _DONE, [_entry()], [_entry(cite=" acceptance_criteria[0] ")], [_KEY], False)
    assert len(out) == 1
    assert "matched only by a base entry of implemented plan" in out[0]


def test_rule_a_passes_a_changed_disposition_or_cite() -> None:
    base = [_entry()]
    assert failures(_PLAN, _DONE, base, [_entry(cite="acceptance_criteria[1]")], [_KEY], False) == []
    assert failures(_PLAN, _DONE, base, [_entry(disposition="refactor")], [_KEY], False) == []
    assert failures(_PLAN, _DONE, [], [_entry()], [_KEY], False) == []


def test_rule_b_fails_a_new_key_with_no_candidate_when_plans_only() -> None:
    out = failures(_PLAN, _DONE, [], [_entry(), {"disposition": "x"}], [], True)
    assert len(out) == 1
    assert "plans-only diff adds entry" in out[0]


def test_rule_b_passes_a_base_key_rewrite_a_candidate_entry_and_a_diff_not_plans_only() -> None:
    base = [_entry()]
    assert failures(_PLAN, _DONE, base, [_entry(cite="acceptance_criteria[1]")], [], True) == []
    assert failures(_PLAN, _DONE, [], [_entry()], [_KEY], True) == []
    assert failures(_PLAN, _DONE, [], [_entry()], [], False) == []
