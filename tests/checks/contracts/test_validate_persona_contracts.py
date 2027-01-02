"""validate_persona_contracts: real tree green, fixture tree green, one red test per rule (T4.10a c2-c8)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from scripts.checks import registry
from scripts.checks.contracts._manifest import ENTRIES
from scripts.checks.contracts.validate_persona_contracts import validate_persona_contracts
from scripts.personas import guidance
from tests.persona_contracts.fixture_tree import (
    CONTRACT_REL,
    EXPECTED,
    MUTATORS,
    RENDERED_REL,
    build_tree,
    edit_contract,
)

_NAMES = ("validate_persona_contracts", "validate_persona_contract_binding")


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return build_tree(tmp_path)


def _run(root: Path | None = None) -> list[str]:
    failed: list[str] = []
    validate_persona_contracts(failed, root)
    return failed


def test_real_tree_green_and_examined() -> None:
    registry.pop_declaration()
    assert _run() == []
    declaration = registry.pop_declaration()
    assert declaration is not None and declaration.kind == "examined" and declaration.count >= 5


def test_fixture_tree_green(tree: Path) -> None:
    assert _run(tree) == []


def test_mutators_and_expectations_cover_the_same_rules() -> None:
    assert set(MUTATORS) == set(EXPECTED)


@pytest.mark.parametrize("rule", sorted(MUTATORS))
def test_red_rule(rule: str, tree: Path) -> None:
    MUTATORS[rule](tree)
    failures = _run(tree)
    assert any(EXPECTED[rule] in f for f in failures), failures


@pytest.mark.parametrize("rule", sorted(MUTATORS))
def test_red_rule_on_fixture_base(rule: str, tmp_path: Path) -> None:
    root = build_tree(tmp_path, kind="fixture")
    MUTATORS[rule](root)
    failures = _run(root)
    assert any(EXPECTED[rule] in f for f in failures), failures


def test_fixture_contract_passes_every_verdict_rule(tmp_path: Path) -> None:
    assert _run(build_tree(tmp_path, kind="fixture")) == []


def test_both_checks_registered_in_both_sequences() -> None:
    entries = {e.name: e for e in ENTRIES}
    for name in _NAMES:
        entry = entries[name]
        assert entry.pre is True and entry.full_segment is not None
        assert entry.pre_globs is None
        assert name in {getattr(step, "name", step) for step in registry.pre_sequence()}
        assert name in {getattr(step, "name", step) for step in registry.full_sequence()}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def test_rendered_prompt_change_requires_version_raise(tree: Path) -> None:
    _git(tree, "init", "-q")
    _git(tree, "config", "user.email", "t@example.com")
    _git(tree, "config", "user.name", "t")
    _git(tree, "add", "-A")
    _git(tree, "commit", "-q", "-m", "base")
    _git(tree, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _run(tree) == []
    edit_contract(tree, lambda c: c.__setitem__("prompt_template", c["prompt_template"] + "More text.\n"), rerender=True)
    assert any("without raising contract_version" in f for f in _run(tree))
    edit_contract(tree, lambda c: c.__setitem__("contract_version", 2), rerender=True)
    assert _run(tree) == []
    assert (tree / CONTRACT_REL).is_file() and (tree / RENDERED_REL).is_file()


def test_unreadable_index_fails_and_skips(tmp_path: Path) -> None:
    registry.pop_declaration()
    failed: list[str] = []
    validate_persona_contracts(failed, tmp_path)
    assert any("unreadable or off its schema" in f for f in failed)
    declaration = registry.pop_declaration()
    assert declaration is not None and declaration.kind == "skipped"


def test_missing_source_file_is_a_failure_not_a_crash(tree: Path) -> None:
    (tree / "docs/ROADMAP-PLATFORM.yaml").unlink()
    assert any("missing or unreadable" in f for f in _run(tree))


def test_prose_containing_a_substring_is_not_a_money_budget(tree: Path) -> None:
    edit_contract(tree, lambda c: c["budget"]["provisional"].__setitem__("measure", "neuron turn counts"), rerender=True)
    assert _run(tree) == []


def test_compute_plane_contract_needs_no_skill_tether(tree: Path) -> None:
    from tests.persona_contracts.fixture_tree import INDEX_REL, edit_text

    edit_text(tree, INDEX_REL, "    kind: verdict\n    contract:", "    kind: compute_plane\n    contract:")
    edit_contract(
        tree,
        lambda c: (c.pop("skill_tether"), c.pop("verdict_consistency"), c.__setitem__("kind", "compute_plane")),
        rerender=True,
    )
    assert _run(tree) == []


def test_compute_plane_contract_with_verdict_rule_is_refused(tree: Path) -> None:
    from tests.persona_contracts.fixture_tree import INDEX_REL, edit_text

    edit_text(tree, INDEX_REL, "    kind: verdict\n    contract:", "    kind: compute_plane\n    contract:")
    edit_contract(tree, lambda c: (c.pop("skill_tether"), c.__setitem__("kind", "compute_plane")), rerender=True)
    assert any("verdict_consistency on a compute_plane contract" in f for f in _run(tree))


def test_row_without_registry_key_is_refused(tree: Path) -> None:
    from tests.persona_contracts.fixture_tree import INDEX_REL, edit_text

    edit_text(tree, INDEX_REL, "    registry_key: fixture-verdict\n", "")
    assert any("is unreadable or off its schema" in f for f in _run(tree))


def test_registry_is_not_read_when_the_index_has_no_rows(tree: Path) -> None:
    from tests.persona_contracts.fixture_tree import INDEX_REL, REGISTRY_REL

    index = tree / INDEX_REL
    head, sep, _ = index.read_text(encoding="utf-8").rpartition("\npersonas:")
    assert sep
    index.write_text(head + "\npersonas: []\n", encoding="utf-8")
    (tree / REGISTRY_REL).unlink()
    assert not any("source registry" in f or "registry_key" in f for f in _run(tree))


def test_array_only_rule_is_accepted(tree: Path) -> None:
    rule = {"cases": [{"verdict": "REVISE", "any": [{"array": "findings"}]}], "otherwise": "PROCEED"}
    edit_contract(tree, lambda c: c.__setitem__("verdict_consistency", rule), rerender=True)
    assert _run(tree) == []


def test_verdict_contract_without_rule_is_refused(tree: Path) -> None:
    edit_contract(tree, lambda c: c.pop("verdict_consistency"), rerender=True)
    assert any("missing required field(s)" in f for f in _run(tree))


def _declare_slot(c: dict[str, Any], slot: str = "project_guidance") -> None:
    c["input_schema"]["properties"][slot] = {"type": "string", "description": "Project guidance."}
    c["input_schema"]["required"].append(slot)
    c["capabilities"].append(f"read_input:{slot}")
    c["guidance_slots"] = [slot]


def _add_guidance(root: Path, slot: str = "project_guidance") -> Path:
    path = root / f"ontheloop/guidance/fixture_verdict/{slot}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Flag a bucket name written into code.\n", encoding="utf-8")
    return path


def _slot_mutation(name: str) -> Callable[[dict[str, Any]], None]:
    def change(c: dict[str, Any]) -> None:
        _declare_slot(c)
        props = c["input_schema"]["properties"]
        if name == "not_a_list":
            c["guidance_slots"] = "project_guidance"
        elif name == "duplicated":
            c["guidance_slots"] = ["project_guidance", "project_guidance"]
        elif name == "bad_name":
            c["guidance_slots"] = ["Bad/Name"]
        elif name == "head_filled":
            c["guidance_slots"] = ["plan"]
        elif name == "absent_property":
            del props["project_guidance"]
        elif name == "wrong_type":
            props["project_guidance"] = {"type": "integer"}
        elif name == "extra_keyword":
            props["project_guidance"] = {"type": "string", "minLength": 1}
        elif name == "description_not_string":
            props["project_guidance"] = {"type": "string", "description": 5}
        elif name == "not_required":
            c["input_schema"]["required"].remove("project_guidance")
        elif name == "no_capability":
            c["capabilities"].remove("read_input:project_guidance")
        elif name == "properties_not_mapping":
            c["input_schema"]["properties"] = ["x"]
        elif name == "required_not_list":
            c["input_schema"]["required"] = "change_id head_sha project_guidance"

    return change


_SLOT_REFUSALS = (
    "duplicated",
    "bad_name",
    "head_filled",
    "absent_property",
    "wrong_type",
    "extra_keyword",
    "description_not_string",
    "not_required",
    "no_capability",
    "properties_not_mapping",
    "required_not_list",
)


@pytest.mark.parametrize("name", _SLOT_REFUSALS)
def test_malformed_guidance_slot_is_refused(tree: Path, name: str) -> None:
    edit_contract(tree, _slot_mutation(name), rerender=False)
    assert any("guidance_slots" in f for f in _run(tree)), name


def test_well_formed_and_empty_guidance_slots_pass(tree: Path) -> None:
    edit_contract(tree, _declare_slot, rerender=True)
    added = _add_guidance(tree)
    failures = _run(tree)
    assert len(failures) == 1 and failures[0].startswith("guidance evidence: fixture_verdict:"), failures
    added.unlink()
    edit_contract(tree, lambda c: c.__setitem__("guidance_slots", []), rerender=True)
    assert _run(tree) == []
    edit_contract(tree, lambda c: c.__setitem__("input_schema", {**c["input_schema"], "properties": ["x"]}))
    assert not any("guidance_slots" in f for f in _run(tree))


def test_slot_contract_needs_guidance_evidence(tmp_path: Path) -> None:
    fixture = build_tree(tmp_path / "fixture", kind="fixture")
    edit_contract(fixture, lambda c: c.__setitem__("guidance_slots", ["fixture_guidance"]), rerender=False)
    failures = [f for f in _run(fixture) if f.startswith("guidance evidence:")]
    assert len(failures) == 1 and failures[0].startswith("guidance evidence: fixture_verdict:"), failures
    verdict = build_tree(tmp_path / "verdict")
    edit_contract(verdict, _declare_slot, rerender=True)
    _add_guidance(verdict)
    failures = _run(verdict)
    assert len(failures) == 1 and failures[0].startswith("guidance evidence: fixture_verdict:"), failures


def test_a_file_slot_needs_an_owner_only_once_its_file_holds_text(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    edit_contract(tree, _declare_slot, rerender=True)
    assert _run(tree) == []
    _add_guidance(tree)
    assert [f for f in _run(tree) if "no owner in .github/CODEOWNERS" in f] == _run(tree) != []
    owners = tree / ".github/CODEOWNERS"
    owners.parent.mkdir()
    owners.write_text("/ontheloop/guidance/fixture_verdict/ @someone\n", encoding="utf-8")
    assert _run(tree) == []
    monkeypatch.setitem(guidance._REGISTRY, "project_guidance", lambda base, persona, slot: "")
    assert len(_run(tree)) == 1


def test_guidance_home_outside_boundary_patterns_is_refused(tree: Path) -> None:
    caps = tree / "config/agent/executor/capabilities.yaml"
    caps.write_text(caps.read_text(encoding="utf-8").replace("  - ontheloop/guidance/\n", ""), encoding="utf-8")
    assert any("ontheloop/guidance/" in f and "leash" in f for f in _run(tree))


def test_non_list_guidance_slots_is_off_schema(tree: Path) -> None:
    edit_contract(tree, _slot_mutation("not_a_list"), rerender=False)
    assert any("off its schema" in f for f in _run(tree))


def _tree_contract(caps: list[str], budget: Any = "good", failure: bool = True) -> Callable[[dict[str, Any]], None]:
    def edit(c: dict[str, Any]) -> None:
        c["capabilities"] = [*c["capabilities"], *caps]
        if budget == "good":
            c["budget"]["read_tree"] = {
                "max_calls": 5,
                "max_read_bytes": 100,
                "max_search_results": 10,
                "max_total_bytes": 999,
            }
        elif budget is not None:
            c["budget"]["read_tree"] = budget
        if failure:
            c["failure_outputs"] = [*c["failure_outputs"], {"id": "review_incomplete", "meaning": "A read limit was reached."}]

    return edit


def test_read_tree_contract_rules(tmp_path: Path) -> None:
    def failures(name: str, edit: Callable[[dict[str, Any]], None]) -> list[str]:
        root = build_tree(tmp_path / name)
        edit_contract(root, edit, rerender=True)
        return _run(root)

    assert not [f for f in failures("ok", _tree_contract(["read_tree:head", "read_tree:main"])) if "read_tree" in f]
    good = {"max_calls": 5, "max_read_bytes": 100, "max_search_results": 10, "max_total_bytes": 999}
    bad = {
        "parameter": (_tree_contract(["read_tree:other"]), "head or main"),
        "bare": (_tree_contract(["read_tree"]), "needs a parameter"),
        "no budget": (_tree_contract(["read_tree:head"], budget=None), "budget.read_tree mapping"),
        "no failure output": (_tree_contract(["read_tree:head"], failure=False), "review_incomplete"),
        "bool": (_tree_contract(["read_tree:head"], {**good, "max_calls": True}), "max_calls"),
        "zero": (_tree_contract(["read_tree:head"], {**good, "max_calls": 0}), "max_calls"),
        "negative": (_tree_contract(["read_tree:head"], {**good, "max_read_bytes": -1}), "max_read_bytes"),
        "string": (_tree_contract(["read_tree:head"], {**good, "max_total_bytes": "9"}), "max_total_bytes"),
        "float": (_tree_contract(["read_tree:head"], {**good, "max_search_results": 1.5}), "max_search_results"),
        "missing key": (_tree_contract(["read_tree:head"], {k: v for k, v in good.items() if k != "max_calls"}), "max_calls"),
        "unknown key": (
            _tree_contract(["read_tree:head"], {**good, "max_depth": 3}),
            "unknown key budget.read_tree.max_depth",
        ),
        "not a mapping": (_tree_contract(["read_tree:head"], [1]), "budget.read_tree mapping"),
        "repeated": (_tree_contract(["read_tree:head", "read_tree:head"]), "more than once"),
        "budget without capability": (_tree_contract([]), "without a read_tree capability"),
    }
    for name, (edit, needle) in bad.items():
        found = failures(name.replace(" ", "_"), edit)
        assert any(needle in f for f in found), (name, found)
    assert _run() == []


def test_check_refuses_bad_wrap_up(tree: Path) -> None:
    from src.persona_backends.contract import wrap_up_problem

    edit_contract(tree, lambda c: c["budget"].__setitem__("wrap_up", {"notice_turns_left": 3}), rerender=True)
    problem = wrap_up_problem({"wrap_up": {"notice_turns_left": 3}}, 6)
    assert problem is not None and any(problem in f for f in _run(tree))
    edit_contract(
        tree, lambda c: c["budget"].__setitem__("wrap_up", {"notice_turns_left": 3, "stop_tools_turns_left": 1}), rerender=True
    )
    assert not [f for f in _run(tree) if "wrap_up" in f]


def test_check_refuses_bad_whole_reads(tree: Path) -> None:
    def bad(contract: dict[str, Any]) -> None:
        contract["budget"]["whole_reads"] = [{"blob": "absent", "headings": ["## "], "verdicts": ["PROCEED"]}]

    edit_contract(tree, bad, rerender=True)
    assert any("whole_reads blob 'absent'" in f for f in _run(tree))

    def good(contract: dict[str, Any]) -> None:
        blob = next(c.split(":", 1)[1] for c in contract["capabilities"] if c.startswith("read_input:"))
        verdict = contract["output_schema"]["properties"]["verdict"]["enum"][0]
        contract["budget"]["whole_reads"] = [{"blob": blob, "headings": ["## "], "verdicts": [verdict]}]
        contract["failure_outputs"].append({"id": "changes_unread", "meaning": "A result came before every line was read."})

    edit_contract(tree, good, rerender=True)
    assert not [f for f in _run(tree) if "whole_reads" in f]
