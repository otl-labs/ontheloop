"""The checks whose import closure reaches the rec and decision read models glob their home (rec-5895).

rec-5866 moves RecRecord and DecisionRecord into src/schemas/; these entries already glob the executor home they
leave, so each must also glob src/schemas before the move or validate_pre_glob_closure fails on it.
"""

from __future__ import annotations

import importlib

import pytest

_EXPECTED = (
    ("contracts", "validate_ops_rule_source", "src/schemas/rec.py"),
    ("deps", "validate_presubmit_tool_pin_escalation", "src/schemas/**"),
    ("ops_governance", "validate_recommendations_schema", "src/schemas/**"),
    ("verification", "validate_hermeticity_flags", "src/schemas/**"),
    ("verification", "validate_verification_registry", "src/schemas/**"),
    ("verification", "validate_differential_gate_baseline", "src/schemas/**"),
    ("verification", "validate_graduated_rerun_plan_readers", "src/schemas/**"),
)


@pytest.mark.parametrize(("domain", "name", "glob"), _EXPECTED)
def test_entry_globs_the_read_model_home(domain: str, name: str, glob: str) -> None:
    entries = importlib.import_module(f"scripts.checks.{domain}._manifest").ENTRIES
    (entry,) = [e for e in entries if e.name == name]
    assert glob in (entry.pre_globs or ()), f"{domain}/{name} must glob {glob}"
