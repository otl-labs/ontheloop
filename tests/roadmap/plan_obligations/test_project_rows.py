"""The rows file of path role plan_obligation_rows: what counts as no rule, whose file is read, and where the grammar is."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

from scripts.paths import PathRoleError, ProjectRootNotFound, contract, current, role, role_rel
from scripts.release import shipped_contract
from scripts.roadmap import plan_lint, plan_obligations
from scripts.roadmap.plan_lint._rows import load_frozen, load_rows
from scripts.session import coordinator_copy
from tests.fixtures import plan_lint_fixtures as fx


def _rule(**entry: Any) -> dict[str, Any]:
    base = {"label": "x", "enforced_by": "validate_check_accounting", "why_not_a_scope_row": "why", "fires_on": ["Create"]}
    return {"trigger": {"file_pattern": "^x$", "action": "Create"}, "enforced_elsewhere": [{**base, **entry}]}


def _rows(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "rows.yaml"
    path.write_text(text, encoding="utf-8")
    return path


class TestLoadObligationMap:
    def test_real_contract_loads(self) -> None:
        rules, error = plan_obligations.load_obligation_map()
        assert error is None
        assert rules
        assert any(rule.get("trigger") for rule in rules)

    def test_missing_contract_reports_error_never_raises(self, tmp_path: Path) -> None:
        rules, error = plan_obligations.load_obligation_map(tmp_path / "absent.yaml")
        assert rules == []
        assert error is not None and "could not read" in error

    def test_malformed_yaml_reports_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("key: [unterminated", encoding="utf-8")
        rules, error = plan_obligations.load_obligation_map(bad)
        assert rules == []
        assert error is not None and "could not parse" in error

    def test_non_mapping_top_level_reports_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("- 1\n- 2\n", encoding="utf-8")
        rules, error = plan_obligations.load_obligation_map(bad)
        assert rules == []
        assert error is not None and "not a YAML mapping" in error

    def test_missing_registration_surfaces_key_reports_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("contract:\n  id: x\n", encoding="utf-8")
        rules, error = plan_obligations.load_obligation_map(bad)
        assert rules == []
        assert error is not None and "registration_surfaces" in error


def test_an_explicit_empty_mapping_means_no_rules(tmp_path: Path) -> None:
    rows = _rows(tmp_path, "registration_surfaces: {}\n")
    assert plan_obligations.load_obligation_map(rows) == ([], None)
    assert plan_obligations.validate_obligation_grammar(rows) == []


@pytest.mark.parametrize(
    "text", ["", "registration_surfaces:\n", "registration_surfaces: []\n", "registration_surfaces: none\n"]
)
def test_no_other_shape_means_no_rules(tmp_path: Path, text: str) -> None:
    rows = _rows(tmp_path, text)
    assert plan_obligations.load_obligation_map(rows)[1]
    assert plan_obligations.validate_obligation_grammar(rows)


@pytest.mark.parametrize(
    "content", [b"# caf\xe9\n", b"x: 2026-13-45\n", b"x: " + b"[" * 3000], ids=["not-utf8", "no-such-date", "too-deep"]
)
def test_a_file_no_reader_can_take_is_a_finding_and_never_raises(tmp_path: Path, content: bytes) -> None:
    rows = tmp_path / "rows.yaml"
    rows.write_bytes(content)
    assert str(rows) in str(plan_obligations.load_obligation_map(rows)[1])
    assert str(rows) in " ".join(plan_obligations.validate_obligation_grammar(rows))
    assert str(rows) in str(load_frozen(rows)[1])
    assert str(rows) in str(load_rows(rows)[1])


@pytest.mark.parametrize("key", ["source", "test", "breaks_when"])
def test_a_freeze_row_without_one_of_its_keys_is_a_finding(tmp_path: Path, key: str) -> None:
    row = {"source": "scripts/x.py", "test": "tests/t.py", "breaks_when": "w"}
    for broken in ({k: v for k, v in row.items() if k != key}, {**row, key: ""}, {**row, key: 3}):
        rows = _rows(tmp_path, yaml.safe_dump({"frozen_companions": [broken]}))
        assert "frozen_companions" in str(load_frozen(rows)[1])
    assert load_frozen(_rows(tmp_path, yaml.safe_dump({"frozen_companions": [row]}))) == ([row], None)


def test_this_repositorys_rows_are_the_ones_it_has() -> None:
    rows = yaml.safe_load(role("plan_obligation_rows").read_text(encoding="utf-8"))
    assert set(rows["registration_surfaces"]) == {
        "new_check_module",
        "new_workflow_file",
        "new_path_without_release_row",
        "new_config_file_without_home",
        "coordinator_playbook_copy",
    }
    assert [row["source"] for row in rows["frozen_companions"]] == ["scripts/session/preflight.py"]


@pytest.mark.parametrize("action", ["Create", "Modify"])
def test_a_plan_that_edits_a_playbook_source_lists_the_plugins_copy(tmp_path: Path, action: str) -> None:
    copies = sorted((current().project_root / coordinator_copy.PLUGIN_COPY).iterdir())
    assert "coordinator.yaml" in [copy.name for copy in copies]
    for copy in copies:
        source, listed = f"docs/contracts/{copy.name}", f"{coordinator_copy.PLUGIN_COPY}/{copy.name}"
        alone = fx.write_yaml(tmp_path, "PLAN-a.yaml", fx.make_plan((source, action, "p")))
        both = fx.write_yaml(tmp_path, "PLAN-b.yaml", fx.make_plan((source, action, "p"), (listed, action, "p")))
        assert listed in " ".join(plan_obligations.evaluate_plan(alone))
        assert listed not in " ".join(plan_obligations.evaluate_plan(both))


def test_the_contract_states_every_guard_the_code_applies(tmp_path: Path) -> None:
    stated = yaml.safe_load(contract("plan-obligations.yaml").read_text(encoding="utf-8"))["registration_rules"]["guards"]
    rules = {
        "a": _rule(path_template="p", why_not_a_scope_row="", fires_on=[]),
        "b": _rule(enforced_by="validate_terraform_try"),
        "c": _rule(enforced_by="no_such_check"),
    }
    found = plan_obligations.validate_obligation_grammar(_rows(tmp_path, yaml.safe_dump({"registration_surfaces": rules})))
    assert set(re.findall(r"\b(G\d)\b", " ".join(found))) == set(stated)


def _keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node).union(*map(_keys, node.values()))
    return set().union(*map(_keys, node)) if isinstance(node, list) else set()


def test_the_contract_states_every_key_our_rules_use() -> None:
    stated = contract("plan-obligations.yaml").read_text(encoding="utf-8").split("\nregistration_rules:\n")[1]
    stated = stated.split("\nderived_findings:\n")[0]
    rows = yaml.safe_load(role("plan_obligation_rows").read_text(encoding="utf-8"))
    used = _keys(list(rows["registration_surfaces"].values())) | _keys(rows["frozen_companions"])
    assert "exact_only" in used and {key for key in used if not re.search(rf"\b{key}\b", stated)} == set()


def test_an_unresolvable_role_is_a_finding_and_never_raises(tmp_path: Path) -> None:
    plan = fx.make_plan(("scripts/x.py", "Modify", "p"))
    path = fx.write_yaml(tmp_path, "PLAN-x.yaml", plan)
    broken = PathRoleError("no table")
    with patch.object(plan_obligations, "role", side_effect=broken), patch.object(plan_lint, "role_rel", side_effect=broken):
        assert "no path for the file" in " ".join(plan_obligations.evaluate_plan(path, data_root=tmp_path))
        assert "no path for the file" in plan_obligations.validate_obligation_grammar()[-1]
        assert plan_lint.derive(plan, tmp_path).gating == ["plan_lint raised PathRoleError: no table"]


def test_a_missing_project_root_is_a_finding_of_the_rules(tmp_path: Path) -> None:
    with patch.object(plan_obligations, "role", side_effect=ProjectRootNotFound("no root")):
        rules, error = plan_obligations.load_obligation_map()
    assert rules == [] and error == "no path for the file of path role plan_obligation_rows: no root"


def test_a_block_back_in_the_contract_is_a_finding(tmp_path: Path) -> None:
    held = tmp_path / "contract.yaml"
    held.write_text("registration_surfaces: {}\nfrozen_companions: []\n", encoding="utf-8")
    with patch.object(plan_obligations, "_CONTRACT_PATH", held):
        live = plan_obligations.validate_obligation_grammar()
    given = plan_obligations.validate_obligation_grammar(_rows(tmp_path, "registration_surfaces: {}\n"), contract_path=held)
    assert live == given and len(live) == 2
    assert all("belongs in the file of path role plan_obligation_rows" in line for line in live)
    held.unlink()
    with patch.object(plan_obligations, "_CONTRACT_PATH", held):
        assert "could not read" in plan_obligations.validate_obligation_grammar()[0]


def test_a_data_root_never_supplies_its_own_rows(tmp_path: Path) -> None:
    """The plan critic reads a plan from the change under review and the rows from the trusted checkout."""
    head, trusted = tmp_path / "head", tmp_path / "trusted"
    for root in (head, trusted):
        fx.write_contract(root, frozen=[{"source": "scripts/x.py", "test": f"{root.name}_test", "breaks_when": "w"}])
    path = fx.write_yaml(head, "PLAN-x.yaml", fx.make_plan(("scripts/x.py", "Modify", "p")))
    with patch.object(plan_obligations, "ROOT", trusted):
        report = plan_obligations.build_report(path, data_root=head)
        assert "trusted_test" in report and "head_test" not in report
        (trusted / role_rel("plan_obligation_rows")).unlink()
        assert "frozen_companions" in " ".join(plan_obligations.evaluate_plan(path, data_root=head))


def test_plan_obligations_ships_its_grammar_without_our_rules() -> None:
    name = "plan-obligations.yaml"
    shipped = yaml.safe_load(shipped_contract.shipped_contract(name))
    assert set(shipped) == {"contract", "amendment_log", "registration_rules", "derived_findings"}
    own = yaml.safe_load(role("plan_obligation_rows").read_text(encoding="utf-8"))
    for key in ("registration_surfaces", "frozen_companions"):
        with pytest.raises(shipped_contract.NotShippable, match=f"own block at {key}"):
            shipped_contract.shipped_form(name, yaml.safe_dump({**shipped, key: own[key]}))
