"""Temporary repo tree for the persona contract checks: a fixture verdict persona plus copies of the real inputs.

A plain helper module (not a conftest) so tests under tests/checks/contracts/ can import it. It lives under
tests/persona_contracts/ so the executor boundary row for that directory covers it.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Callable

import yaml

from scripts.ops_portal.source_registry import part_rels
from scripts.persona_contracts.render import render, sha256_hex
from scripts.persona_contracts.schema import PersonaContract, load_index

REAL = Path(__file__).resolve().parents[2]
PERSONA = "fixture_verdict"
CONTRACT_REL = f"docs/contracts/personas/{PERSONA}.yaml"
RENDERED_REL = f"docs/contracts/personas/rendered/{PERSONA}.txt"
INDEX_REL = "docs/contracts/executor-personas.yaml"
REGISTRY_REL, REGISTRY_INSTANCE_REL = part_rels()
SKILL_REL = ".claude/skills/fixture-verdict/SKILL.md"
VERDICT_LINE = "Verdict: PROCEED or REVISE"
VERDICT_RULE = "Return REVISE when any blocking finding remains, else PROCEED."
RULE: dict[str, Any] = {
    "cases": [{"verdict": "REVISE", "any": [{"array": "findings", "field": "severity", "in": ["blocking"]}]}],
    "otherwise": "PROCEED",
}
_COND: dict[str, Any] = {"array": "findings", "field": "severity", "in": ["blocking"]}
MALFORMED_RULES: dict[str, Any] = {
    "missing_otherwise": {"cases": RULE["cases"]},
    "empty_cases": {"cases": [], "otherwise": "PROCEED"},
    "case_without_any": {"cases": [{"verdict": "REVISE"}], "otherwise": "PROCEED"},
    "empty_any": {"cases": [{"verdict": "REVISE", "any": []}], "otherwise": "PROCEED"},
    "field_without_in": {
        "cases": [{"verdict": "REVISE", "any": [{"array": "findings", "field": "severity"}]}],
        "otherwise": "PROCEED",
    },
    "empty_in": {"cases": [{"verdict": "REVISE", "any": [{**_COND, "in": []}]}], "otherwise": "PROCEED"},
    "extra_key": {**RULE, "extra": 1},
    "non_list_in": {"cases": [{"verdict": "REVISE", "any": [{**_COND, "in": "blocking"}]}], "otherwise": "PROCEED"},
    "non_str_verdict": {"cases": [{"verdict": 5, "any": [_COND]}], "otherwise": "PROCEED"},
    "non_str_array": {"cases": [{"verdict": "REVISE", "any": [{**_COND, "array": 5}]}], "otherwise": "PROCEED"},
    "case_not_mapping": {"cases": ["REVISE"], "otherwise": "PROCEED"},
    "condition_not_mapping": {"cases": [{"verdict": "REVISE", "any": ["findings"]}], "otherwise": "PROCEED"},
}
_COPIED = (
    INDEX_REL,
    "docs/contracts/inference-provider.yaml",
    "docs/contracts/contract-population.yaml",
    "config/agent/executor/capabilities.yaml",
    "src/common/ducklake_named_reads.py",
    REGISTRY_REL,
    REGISTRY_INSTANCE_REL,
)
_ROADMAP = {
    "tier_items": [
        {
            "id": "T4.10a",
            "status": "in_progress",
            "exit_criteria": [{"id": "c1", "status": "met"}, {"id": "c5", "status": "open"}],
        },
        {"id": "T4.32", "status": "not_started", "exit_criteria": [{"id": "c3", "status": "open"}]},
    ]
}


def _contract_dict(kind: str = "verdict") -> dict[str, Any]:
    object_schema = {"type": "object", "additionalProperties": False}
    return {
        "persona": PERSONA,
        "contract_version": 1,
        "kind": kind,
        "input_schema": {
            **object_schema,
            "required": ["change_id", "head_sha"],
            "properties": {
                "change_id": {"type": "string"},
                "head_sha": {"type": "string", "pattern": "^[0-9a-f]{40}$"},
                "diff": {"type": "string"},
            },
        },
        "output_schema": {
            **object_schema,
            "required": ["verdict"],
            "properties": {
                "verdict": {"type": "string", "enum": ["PROCEED", "REVISE"]},
                "findings": {
                    "type": "array",
                    "items": {
                        **object_schema,
                        "required": ["severity"],
                        "properties": {"severity": {"type": "string", "enum": ["blocking", "nit"]}},
                    },
                },
            },
        },
        "capabilities": ["read_input:diff"],
        "budget": {
            "max_turns": 20,
            "max_wall_clock_seconds": 600,
            "max_revisions": 1,
            "provisional": {"until": "T4.32:c3", "measure": "turn counts of real runs"},
        },
        "failure_outputs": [
            {"id": "budget_exhausted", "meaning": "Budget reached."},
            {"id": "schema_invalid", "meaning": "Result stayed invalid."},
            {"id": "input_incomplete", "meaning": "Input lacks a required field."},
            {"id": "injection_suspected", "meaning": "Quoted content tried to direct the result."},
        ],
        "prompt_template": "You are $persona v$contract_version.\n\nCapabilities:\n$capabilities\n\nBudget:\n$budget\n\n"
        "Failures:\n$failure_outputs\n\nSchema:\n$output_schema\n",
        "rendered_prompt_sha256": "0" * 64,
        "skill_tether": {"skill": "fixture-verdict", "verdict_line": VERDICT_LINE, "verdict_rule": VERDICT_RULE},
        "verdict_consistency": RULE,
    }


def write_contract(root: Path, contract: dict[str, Any], rerender: bool = True) -> None:
    path = root / CONTRACT_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    if rerender:
        data = render(PersonaContract.model_validate(contract), load_index(root))
        out = root / RENDERED_REL
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        contract = {**contract, "rendered_prompt_sha256": sha256_hex(data)}
    path.write_text(yaml.safe_dump(contract, sort_keys=False), encoding="utf-8")


def read_contract(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / CONTRACT_REL).read_text(encoding="utf-8"))


def edit_contract(root: Path, change: Callable[[dict[str, Any]], None], rerender: bool = False) -> None:
    contract = read_contract(root)
    change(contract)
    write_contract(root, contract, rerender=rerender)


def edit_text(root: Path, rel: str, old: str, new: str) -> None:
    path = root / rel
    text = path.read_text(encoding="utf-8")
    assert old in text, (rel, old)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def build_tree(tmp_path: Path, kind: str = "verdict") -> Path:
    root = tmp_path / "tree"
    for rel in _COPIED:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REAL / rel, root / rel)
    row = (
        f"personas:\n  - persona: fixture_verdict\n    kind: {kind}\n"
        f"    contract: {CONTRACT_REL}\n    rendered_prompt: {RENDERED_REL}\n"
        '    implementation: {status: pending, owning_item: "T4.10a:c5"}\n'
        "    registry_key: fixture-verdict\n"
    )
    registry_file = root / REGISTRY_REL
    registry_file.write_text(
        registry_file.read_text(encoding="utf-8").rstrip("\n") + "\n  - canonical_id: fixture-verdict\n", encoding="utf-8"
    )
    index = root / INDEX_REL
    head, sep, _ = index.read_text(encoding="utf-8").rpartition("\npersonas:")
    assert sep, (INDEX_REL, "personas")
    # One file, as a project with no part of its own has it: the closed list stands in the contract.
    listed = f"\nfixture_kind:\n  personas: {[PERSONA] if kind == 'fixture' else []}\n"
    assert "\nfixture_kind:\n" in head
    head = head.replace("\nfixture_kind:\n", listed, 1)
    index.write_text(head + "\n" + row, encoding="utf-8")
    (root / "docs/ROADMAP-PLATFORM.yaml").write_text(yaml.safe_dump(_ROADMAP), encoding="utf-8")
    skill = root / SKILL_REL
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(f"# Fixture\n\n{VERDICT_LINE}\n\n{VERDICT_RULE}\n", encoding="utf-8")
    write_contract(root, _contract_dict(kind))
    return root


def _cap(root: Path, change: Callable[[dict[str, Any]], None]) -> None:
    edit_contract(root, change, rerender=True)


def _set(key: str, value: Any) -> Callable[[Path], None]:
    return lambda root: edit_contract(root, lambda c: c.__setitem__(key, value), rerender=True)


def _budget(key: str, value: Any) -> Callable[[Path], None]:
    return lambda root: edit_contract(root, lambda c: c["budget"].__setitem__(key, value), rerender=True)


def _drop_output_schema(root: Path) -> None:
    edit_contract(root, lambda c: c.pop("output_schema"))


def _stale_prompt(root: Path) -> None:
    out = root / RENDERED_REL
    out.write_bytes(out.read_bytes() + b"extra\n")


def _clause_missing(root: Path) -> None:
    out = root / RENDERED_REL
    data = out.read_bytes()
    out.write_bytes(data.split(b"\n\n", 1)[1])


def _bad_hash(root: Path) -> None:
    edit_contract(root, lambda c: c.__setitem__("rendered_prompt_sha256", "f" * 64))


def _drop_head_sha(root: Path) -> None:
    edit_contract(root, lambda c: c["input_schema"]["required"].remove("head_sha"), rerender=True)


def _off_dialect(root: Path) -> None:
    edit_contract(root, lambda c: c["output_schema"].__setitem__("oneOf", []), rerender=True)


def _drop_failure(root: Path) -> None:
    edit_contract(root, lambda c: c["failure_outputs"].pop(), rerender=True)


def _tether_missing(root: Path) -> None:
    edit_text(root, SKILL_REL, VERDICT_LINE, "Verdict: something else")


def _tether_tokens(root: Path) -> None:
    edit_contract(
        root, lambda c: c["output_schema"]["properties"]["verdict"].__setitem__("enum", ["PROCEED", "STOP"]), rerender=True
    )


def _vocab_target(root: Path) -> None:
    edit_text(root, INDEX_REL, "target: input", "target: forge")


def _vocab_bound_verb(root: Path) -> None:
    edit_text(root, INDEX_REL, "tool: read_repo}", "tool: merge}")


def _vocab_write_personas(root: Path) -> None:
    edit_text(root, INDEX_REL, "personas: [implement_agent]", "personas: [implement_agent, fixture_verdict]")


def _vocab_server(root: Path) -> None:
    edit_text(root, INDEX_REL, "server: scripts/agent_sdk/mcp_server.py", "server: scripts/other.py")


def _leash_uncovered(root: Path) -> None:
    edit_text(root, "config/agent/executor/capabilities.yaml", "  - scripts/persona_contracts/\n", "")


def _values_ref_broken(root: Path) -> None:
    edit_text(root, INDEX_REL, "vocabulary.axes.persona_backend", "vocabulary.axes.nothing")


def _backend_outside(root: Path) -> None:
    edit_text(root, INDEX_REL, "built_before_mvp: [litellm]", "built_before_mvp: [litellm, nonesuch]")


def _provisional_bare(root: Path) -> None:
    edit_contract(root, lambda c: c["budget"].__setitem__("provisional", True), rerender=True)


def _contract_unreadable(root: Path) -> None:
    (root / CONTRACT_REL).write_text("- not\n- a mapping\n", encoding="utf-8")


def _contract_off_schema(root: Path) -> None:
    edit_contract(root, lambda c: c.__setitem__("unexpected", 1))


def _persona_mismatch(root: Path) -> None:
    edit_contract(root, lambda c: c.__setitem__("kind", "compute_plane"))


def _rendered_missing(root: Path) -> None:
    (root / RENDERED_REL).unlink()


def _template_unrenderable(root: Path) -> None:
    edit_contract(root, lambda c: c.__setitem__("prompt_template", "$nobody"))


def _tether_file_missing(root: Path) -> None:
    (root / SKILL_REL).unlink()


def _parameter_on_plain(root: Path) -> None:
    edit_contract(root, lambda c: c.__setitem__("capabilities", ["read_repo:x"]), rerender=True)


def _contract_deleted(root: Path) -> None:
    (root / CONTRACT_REL).unlink()


def _key_unregistered(root: Path) -> None:
    edit_text(root, INDEX_REL, "registry_key: fixture-verdict", "registry_key: not-registered")


def _key_tether_mismatch(root: Path) -> None:
    edit_text(root, INDEX_REL, "registry_key: fixture-verdict", "registry_key: code-review")


def _key_duplicate(root: Path) -> None:
    path = root / INDEX_REL
    row = (
        "  - persona: fixture_twin\n    kind: verdict\n"
        f"    contract: {CONTRACT_REL}\n    rendered_prompt: {RENDERED_REL}\n"
        '    implementation: {status: pending, owning_item: "T4.10a:c5"}\n'
        "    registry_key: fixture-verdict\n"
    )
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + row, encoding="utf-8")


def _registry_unreadable(root: Path) -> None:
    (root / REGISTRY_REL).write_text("source: nothing\n", encoding="utf-8")


def _registry_entry_not_mapping(root: Path) -> None:
    (root / REGISTRY_REL).write_text("entries: [x]\n", encoding="utf-8")


def _rule(rule: Any) -> Callable[[Path], None]:
    return lambda root: edit_contract(root, lambda c: c.__setitem__("verdict_consistency", rule), rerender=True)


def _rule_cond(**change: Any) -> Callable[[Path], None]:
    cond = {**_COND, **change}
    return _rule({"cases": [{"verdict": "REVISE", "any": [cond]}], "otherwise": "PROCEED"})


def _rule_untethered(root: Path) -> None:
    edit_text(root, SKILL_REL, "blocking finding", "serious finding")
    edit_contract(
        root,
        lambda c: c["skill_tether"].__setitem__(
            "verdict_rule", "Return REVISE when any serious finding remains, else PROCEED."
        ),
        rerender=True,
    )


def _set_kind(root: Path, kind: str, listed: bool = True, extra: tuple[str, ...] = ()) -> None:
    path = root / INDEX_REL
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"(  - persona: fixture_verdict\n    kind: )\w+", rf"\g<1>{kind}", text, count=1)
    names = ([PERSONA] if listed else []) + list(extra)
    text = re.sub(r"(fixture_kind:.*?\n  personas: )\[[^\]]*\]", rf"\g<1>[{', '.join(names)}]", text, count=1, flags=re.S)
    path.write_text(text, encoding="utf-8")
    edit_contract(root, lambda c: c.__setitem__("kind", kind), rerender=True)


def _as_fixture(change: Callable[[dict[str, Any]], None]) -> Callable[[Path], None]:
    def mutate(root: Path) -> None:
        _set_kind(root, "fixture")
        edit_contract(root, change, rerender=True)

    return mutate


def _fixture_unlisted(root: Path) -> None:
    _set_kind(root, "fixture", listed=False)


def _fixture_listed_without_row(root: Path) -> None:
    _set_kind(root, "fixture", extra=("ghost_persona",))


def _listed_not_fixture(root: Path) -> None:
    _set_kind(root, "verdict", listed=True)


def _fixture_rekinds_verdict_persona(root: Path) -> None:
    _set_kind(root, "fixture", listed=False, extra=("code_reviewer",))
    path = root / INDEX_REL
    row = (
        "  - persona: code_reviewer\n    kind: fixture\n"
        f"    contract: {CONTRACT_REL}\n    rendered_prompt: {RENDERED_REL}\n"
        '    implementation: {status: pending, owning_item: "T4.10a:c5"}\n'
        "    registry_key: fixture-verdict\n"
    )
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + row, encoding="utf-8")


def _unknown_kind_row(root: Path) -> None:
    edit_text(root, INDEX_REL, "persona: fixture_verdict\n    kind: ", "persona: fixture_verdict\n    kind: mystery #")


def _unknown_kind_contract(root: Path) -> None:
    edit_contract(root, lambda c: c.__setitem__("kind", "mystery"))


MUTATORS: dict[str, Callable[[Path], None]] = {
    "contract_file_deleted": _contract_deleted,
    "parameter_missing_on_read_input": _set("capabilities", ["read_input"]),
    "values_ref_broken": _values_ref_broken,
    "backend_outside_values": _backend_outside,
    "provisional_bare": _provisional_bare,
    "contract_unreadable": _contract_unreadable,
    "contract_off_schema": _contract_off_schema,
    "persona_kind_mismatch": _persona_mismatch,
    "rendered_prompt_missing": _rendered_missing,
    "template_unrenderable": _template_unrenderable,
    "skill_tether_file_missing": _tether_file_missing,
    "parameter_on_plain_capability": _parameter_on_plain,
    "missing_schema": _drop_output_schema,
    "harness_tool_name": _set("capabilities", ["Bash"]),
    "unknown_capability": _set("capabilities", ["deploy_prod"]),
    "hub_and_spoke": _set("capabilities", ["run_persona"]),
    "persona_parameter": _set("capabilities", [f"read_input:{PERSONA}"]),
    "parameter_outside_domain_blob": _set("capabilities", ["read_input:nothing"]),
    "parameter_outside_domain_named_read": _set("capabilities", ["warehouse_read:not_a_read"]),
    "edit_repo_outside_implement_agent": _set("capabilities", ["edit_repo"]),
    "repo_capability_in_verdict": _set("capabilities", ["read_repo"]),
    "unbounded_budget_null": _budget("max_turns", None),
    "unbounded_budget_over_ceiling": _budget("max_turns", 9999),
    "unbounded_budget_missing": lambda root: edit_contract(root, lambda c: c["budget"].pop("max_revisions"), rerender=True),
    "dollar_budget_key": _budget("max_cost_usd", 5),
    "dollar_budget_value": _budget("note", "five dollars of spend"),
    "provisional_until_not_open": _budget("provisional", {"until": "T4.10a:c1", "measure": "x"}),
    "failure_output_missing": _drop_failure,
    "input_schema_head_sha": _drop_head_sha,
    "schema_dialect": _off_dialect,
    "rendered_prompt_stale": _stale_prompt,
    "rendered_prompt_clause_missing": _clause_missing,
    "rendered_prompt_hash": _bad_hash,
    "skill_tether_line": _tether_missing,
    "skill_tether_tokens": _tether_tokens,
    "refused_target": _vocab_target,
    "refused_bound_verb": _vocab_bound_verb,
    "write_capability_personas": _vocab_write_personas,
    "warehouse_server": _vocab_server,
    "leash_not_in_boundary": _leash_uncovered,
    "registry_key_unregistered": _key_unregistered,
    "registry_key_tether_mismatch": _key_tether_mismatch,
    "registry_key_duplicate": _key_duplicate,
    "registry_unreadable": _registry_unreadable,
    "registry_entry_not_mapping": _registry_entry_not_mapping,
    **{f"verdict_rule_malformed_{name}": _rule(rule) for name, rule in MALFORMED_RULES.items()},
    "verdict_rule_array": _rule_cond(array="nonesuch"),
    "verdict_rule_field": _rule_cond(field="nonesuch"),
    "verdict_rule_in_outside_enum": _rule_cond(**{"in": ["blocking", "fatal"]}),
    "verdict_rule_coverage": _rule({**RULE, "otherwise": "REVISE"}),
    "verdict_rule_untethered": _rule_untethered,
    "fixture_repo_target": _as_fixture(lambda c: c.__setitem__("capabilities", ["read_repo"])),
    "fixture_without_tether": _as_fixture(lambda c: c.pop("skill_tether")),
    "fixture_without_rule": _as_fixture(lambda c: c.pop("verdict_consistency")),
    "fixture_over_budget": _as_fixture(lambda c: c["budget"].__setitem__("max_turns", 9999)),
    "fixture_unlisted": _fixture_unlisted,
    "fixture_rekinds_verdict_persona": _fixture_rekinds_verdict_persona,
    "fixture_listed_without_row": _fixture_listed_without_row,
    "fixture_listed_not_fixture": _listed_not_fixture,
    "unknown_kind_row": _unknown_kind_row,
    "unknown_kind_contract": _unknown_kind_contract,
}

EXPECTED: dict[str, str] = {
    "contract_file_deleted": "missing or unparseable",
    "parameter_missing_on_read_input": "needs a parameter",
    "values_ref_broken": "does not resolve to a values list",
    "backend_outside_values": "outside persona_backend values",
    "provisional_bare": "provisional must be",
    "contract_unreadable": "missing or unparseable",
    "contract_off_schema": "off its schema",
    "persona_kind_mismatch": "must agree",
    "rendered_prompt_missing": "is missing",
    "template_unrenderable": "does not render",
    "skill_tether_file_missing": "is unreadable",
    "parameter_on_plain_capability": "takes no parameter",
    "missing_schema": "missing required field",
    "harness_tool_name": "harness tool name",
    "unknown_capability": "unknown_capability",
    "hub_and_spoke": "outside the vocabulary",
    "persona_parameter": "persona_parameter",
    "parameter_outside_domain_blob": "parameter outside domain",
    "parameter_outside_domain_named_read": "parameter outside domain",
    "edit_repo_outside_implement_agent": "edit_repo_outside_implement_agent",
    "repo_capability_in_verdict": "repo-target capability",
    "unbounded_budget_null": "unbounded_budget",
    "unbounded_budget_over_ceiling": "unbounded_budget",
    "unbounded_budget_missing": "unbounded_budget",
    "dollar_budget_key": "dollar_budget",
    "dollar_budget_value": "dollar_budget",
    "provisional_until_not_open": "not an open roadmap criterion",
    "failure_output_missing": "lacks required id",
    "input_schema_head_sha": "must declare and require head_sha",
    "schema_dialect": "outside the schema dialect",
    "rendered_prompt_stale": "not equal to a fresh render",
    "rendered_prompt_clause_missing": "does not start with the quoted-content clause",
    "rendered_prompt_hash": "differs from rendered_prompt_sha256",
    "skill_tether_line": "lacks verdict_line",
    "skill_tether_tokens": "differ from output_schema verdict enum",
    "refused_target": "refused_target",
    "refused_bound_verb": "refused_bound_verb",
    "write_capability_personas": "implement_agent] only",
    "warehouse_server": "warehouse_read binding server",
    "leash_not_in_boundary": "is not covered by capabilities.yaml boundary_patterns",
    "registry_key_unregistered": "is not a registered canonical_id",
    "registry_key_tether_mismatch": "differs from skill_tether.skill",
    "registry_key_duplicate": "is not unique",
    "registry_unreadable": "the source registry is unreadable",
    "registry_entry_not_mapping": "the source registry is unreadable",
    **{f"verdict_rule_malformed_{name}": "verdict_consistency is malformed" for name in MALFORMED_RULES},
    "verdict_rule_array": "is not an array of output_schema",
    "verdict_rule_field": "is not an enum property of",
    "verdict_rule_in_outside_enum": "is outside findings[].severity's enum",
    "verdict_rule_coverage": "verdicts differ from the verdict enum",
    "verdict_rule_untethered": "absent from skill_tether.verdict_rule",
    "fixture_repo_target": "fixture contract names repo-target",
    "fixture_without_tether": "missing required field(s) ['skill_tether']",
    "fixture_without_rule": "missing required field(s) ['verdict_consistency']",
    "fixture_over_budget": "budget max_turns=9999",
    "fixture_unlisted": "a fixture row is not named in fixture_kind.personas",
    "fixture_rekinds_verdict_persona": "is a merge-gate persona",
    "fixture_listed_without_row": "ghost_persona, which has no personas row",
    "fixture_listed_not_fixture": "whose row is not kind fixture",
    "unknown_kind_row": "unreadable or off its schema",
    "unknown_kind_contract": "contract is off its schema",
}
