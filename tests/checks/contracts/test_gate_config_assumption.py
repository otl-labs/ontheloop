"""SA-18 (rec-5134, T4.40 c15) tied to the merge gate code it describes.

Paths this module pins, as literals for the fast tier's quoted-path data edge:
"docs/contracts/structural-assumptions.yaml", "docs/contracts/project-configuration.yaml", ".claude/hooks/merge_gate.py".
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import contract_rel
from scripts.session import merge_checks
from scripts.settings.current_homes import load_current_homes

_REPO = Path(__file__).resolve().parents[3]
_HOOK = ".claude/hooks/merge_gate.py"
_CONTRACT = "docs/contracts/structural-assumptions.yaml"
_SETTINGS = "docs/contracts/project-configuration.yaml"


def _yaml(rel: str) -> Any:
    return yaml.safe_load((_REPO / rel).read_text(encoding="utf-8"))


def _sa18() -> dict[str, str]:
    rows = [r for r in _yaml(_CONTRACT)["structural_assumptions"] if r["id"] == "SA-18"]
    assert len(rows) == 1, "exactly one SA-18 row is expected"
    return rows[0]


def _hook_config_path() -> str:
    tree = ast.parse((_REPO / _HOOK).read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "contract_rel"]
    assert len(calls) == 1, f"{_HOOK} names its configuration contract in one contract_rel call"
    return contract_rel(ast.literal_eval(calls[0].args[0]))


def test_sa18_names_the_gate_config_read() -> None:
    row = _sa18()
    assert row["location"] == _HOOK
    assert row["owning_item"] == "T4.40:c33"
    assert row["status"] == "open"
    config = _hook_config_path()
    assert (_REPO / config).is_file()
    text = row["assumption"]
    for needle in (
        config,
        "gates.<persona>.verdict_source",
        merge_checks.VERDICT_APP_ROW,
        "origin/main",
        "merge base",
        "git show",
        "the head only to refuse a change",
        "SA-04",
    ):
        assert needle in text, f"SA-18 must name {needle!r}"


def _defined_tests(rel: str) -> set[str]:
    tree = ast.parse((_REPO / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def test_sa18_cites_live_invariant_tests() -> None:
    text = _sa18()["assumption"]
    cited = "tests/hooks/test_merge_gate_persona_leg.py"
    assert cited in text
    assert (_REPO / cited).is_file()
    defined = _defined_tests(cited)
    assert "test_a_pr_returning_a_row_to_in_session_is_refused_for_an_agent" in defined
    assert "test_nothing_local_turns_a_refusal_into_an_allow" in defined


def test_sa18_trips_when_gates_settings_move() -> None:
    rows = {r["id"]: r for r in _yaml(_SETTINGS)["settings"]}
    homes = load_current_homes()
    verdict_ids = {i for i in rows if i.startswith("gates.") and i.endswith(".verdict_source")}
    expected = {f"gates.{p}.verdict_source" for p in merge_checks.PERSONA_CLASSES.keys() - merge_checks.ROWLESS_PERSONAS}
    assert verdict_ids and verdict_ids == expected, (
        "gates verdict_source rows changed: restate or resolve SA-18 in the same change (T4.40 c33)"
    )
    app_rows = [i for i in rows if i == merge_checks.VERDICT_APP_ROW]
    assert len(app_rows) == 1, (
        "exactly one gates.verdict_app.app_id row: restate or resolve SA-18 in the same change (T4.40 c33)"
    )
    for rid in sorted(verdict_ids | set(app_rows)):
        row = rows[rid]
        assert row["homes"]["ci"] == "project_file", f"{rid} moved: restate or resolve SA-18 in the same change (T4.40 c33)"
        assert homes[rid]["status"] == "open", f"{rid} resolved: restate or resolve SA-18 in the same change (T4.40 c33)"
        assert _HOOK in row["readers"], (
            f"{rid} no longer read by the merge gate: restate or resolve SA-18 in the same change (T4.40 c33)"
        )
