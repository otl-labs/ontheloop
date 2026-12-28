"""terraform_plan_reviewer: registered, startable by no route yet, and never a merge gate."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from scripts.checks.contracts import release_table
from scripts.checks.contracts.validate_persona_contract_binding import validate_persona_contract_binding
from scripts.checks.contracts.validate_persona_contracts import UNGATED_KINDS, _fixture_failures, validate_persona_contracts
from scripts.checks.contracts.validate_project_configuration import (
    ProjectConfigurationBody,
    _check_gate_rows,
    validate_project_configuration,
)
from scripts.llm import tier_selection
from scripts.persona_contracts.findings import RunIdentity, project_result
from scripts.persona_contracts.schema import PersonaIndex
from scripts.personas import execute, override, resolve_pr, route
from scripts.session import merge_checks
from src.persona_backends.contract import load
from src.persona_backends.litellm_backend import _input_check

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "docs/contracts/executor-personas.yaml"
CONTRACT = ROOT / "docs/contracts/personas/terraform_plan_reviewer.yaml"
CONFIG = ROOT / "docs/contracts/project-configuration.yaml"
PERSONA = "terraform_plan_reviewer"
READ = ("terraform_digest", "terraform_change", "plan_purpose")


def _index() -> dict[str, Any]:
    return yaml.safe_load(INDEX.read_text(encoding="utf-8"))


def _row(index: dict[str, Any], persona: str = PERSONA) -> dict[str, Any]:
    return next(r for r in index["personas"] if r["persona"] == persona)


def test_contract_is_registered_and_outside_the_merge_gate() -> None:
    index = _index()
    row = _row(index)
    assert row["kind"] == "apply_verdict" and row["registry_key"] == "terraform-plan-review"
    assert row["implementation"] == {"status": "implemented", "location": "scripts/personas/terraform_review/builder.py"}
    for check in (validate_persona_contracts, validate_persona_contract_binding, validate_project_configuration):
        failed: list[str] = []
        check(failed)
        assert failed == [], failed

    assert PERSONA not in merge_checks.PERSONA_CLASSES and not override.overridable(PERSONA)
    sources = merge_checks.verdict_sources(CONFIG.read_text(encoding="utf-8"))
    assert isinstance(sources, dict) and PERSONA not in sources
    assert PERSONA in execute.keyed_personas(ROOT)


def test_only_the_trusted_plan_starts_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    assert _row(_index())["implementation"]["status"] == "implemented"
    assert PERSONA not in route.bound_personas(ROOT)
    upstream = resolve_pr.trusted_plan_reviewer().UPSTREAM
    assert (ROOT / upstream).is_file() and upstream not in route.UPSTREAM_PATHS


@pytest.mark.parametrize("persona", sorted(merge_checks.PERSONA_CLASSES))
def test_rekinding_a_merge_gate_persona_is_refused(persona: str) -> None:
    index = copy.deepcopy(_index())
    _row(index, persona)["kind"] = "apply_verdict"
    out = _fixture_failures(PersonaIndex.model_validate(index))
    assert any(persona in line and "an apply_verdict persona is a merge-gate persona" in line for line in out), out


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ([], f"{PERSONA}: an apply_verdict row is not named in apply_verdict_personas"),
        ([PERSONA, "ghost"], "apply_verdict_personas names ghost, which has no personas row"),
        ([PERSONA, "plan_critic"], "apply_verdict_personas names plan_critic, whose row is not kind apply_verdict"),
    ],
)
def test_apply_verdict_personas_is_a_closed_list(names: list[str], expected: str) -> None:
    index = {**copy.deepcopy(_index()), "apply_verdict_personas": names}
    assert _fixture_failures(PersonaIndex.model_validate(index)) == [f"Persona contracts: {expected}"]


@pytest.mark.parametrize("names", ["terraform_plan_reviewer", [1]])
def test_a_malformed_closed_list_is_off_the_index_schema(names: Any) -> None:
    with pytest.raises(ValidationError):
        PersonaIndex.model_validate({**copy.deepcopy(_index()), "apply_verdict_personas": names})


def test_the_reviewer_files_are_repository_only() -> None:
    table = release_table.load()
    for path in (
        f"docs/contracts/personas/{PERSONA}.yaml",
        f"docs/contracts/personas/rendered/{PERSONA}.txt",
        ".claude/skills/terraform-plan-review/SKILL.md",
    ):
        assert table.files[path].bucket == "repository_only", path


def test_a_gates_row_for_the_reviewer_is_refused() -> None:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    rows = config["settings"]
    model = next(r for r in rows if r["id"] == "gates.code_reviewer.verdict_source")
    rows.append({**copy.deepcopy(model), "id": f"gates.{PERSONA}.verdict_source"})
    out = _check_gate_rows(ProjectConfigurationBody.model_validate(config), ROOT, {})
    assert any(f"names {PERSONA}, which is not a verdict persona" in line for line in out), out


def test_the_model_reads_the_digest_the_code_change_and_the_purpose_and_nothing_else() -> None:
    loaded = load(CONTRACT)
    assert set(loaded.blob_names) == set(READ)
    raw = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    assert raw["capabilities"] == [f"read_input:{name}" for name in READ]
    assert "no capability to read it" in raw["input_schema"]["properties"]["plan"]["description"]
    value = {"change_id": "c1", "head_sha": "a" * 40, "plan": "", **dict.fromkeys(READ, "x"), "plan_purpose": ""}
    assert _input_check(loaded, value) is None
    assert _input_check(loaded, {**value, "plan_json": "{}"}) is not None
    assert _input_check(loaded, {k: v for k, v in value.items() if k != "terraform_digest"}) is not None


def test_it_judges_by_the_same_standard_as_the_claude_p_reviewer() -> None:
    old = " ".join((ROOT / ".github/actions/subagent-plan-review/review.sh").read_text(encoding="utf-8").split())
    new = " ".join(yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["prompt_template"].split())
    question = "Judge whether the shape of the change is a safe, expected sandbox infrastructure change."
    names_only = "it lists addresses, types, actions and changed attribute names, and for IAM policy statements, Lambda"
    for sentence in (question, names_only):
        assert sentence in old and sentence in new, sentence


def _result(finding_id: str) -> dict[str, Any]:
    finding = {"id": finding_id, "severity": "blocking", "origin": "judgement", "anchor": "a", "title": "t", "detail": "d"}
    return {"outcome": "success", "verdict": "REVISE", "reason": "r", "findings": [finding]}


def test_a_whole_plan_concern_can_block() -> None:
    schema = execute.schema_for(ROOT, PERSONA, "output")
    assert schema is not None
    for good in ("whole-plan", "digest:12", "change:3"):
        jsonschema.validate(_result(good), schema)
    for bad in ("line:12", "whole-plan:2", "purpose:1"):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(_result(bad), schema)
    prompt = " ".join(yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["prompt_template"].split())
    assert "has the id whole-plan, at most once" in prompt and "it can be blocking like any other" in prompt


def test_a_truncated_inert_tail_is_usable_input() -> None:
    raw = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    prompt = " ".join(raw["prompt_template"].split())
    marker = "DIGEST TRUNCATED"
    assert marker in (ROOT / "scripts/ci/terraform_plan_digest.py").read_text(encoding="utf-8")
    assert f"A {marker} marker says only that counts of unchanged entries were left out" in prompt
    assert "so the digest is usable" in prompt
    meaning = next(row["meaning"] for row in raw["failure_outputs"] if row["id"] == "input_unusable")
    assert "cut short" not in meaning and "part-way through an entry" in meaning


def test_its_strings_may_raise_a_finding_and_never_excuse_one() -> None:
    prompt = " ".join(yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["prompt_template"].split())
    assert "They may raise a finding and never excuse one." in prompt
    assert "An entry that nothing accounts for is a blocking finding" in prompt


def test_its_findings_reach_telemetry() -> None:
    identity = RunIdentity(None, None, None, "terraform-plan-review", None, "actions")
    rows = project_result(identity, result=_result("whole-plan"))
    assert [(r.finding_ordinal, r.verdict, r.finding_id, r.severity) for r in rows] == [
        (0, "REVISE", None, None),
        (1, "REVISE", "whole-plan", "blocking"),
    ]


def test_it_runs_at_the_reason_class_in_both_roles() -> None:
    provider, config = tier_selection.load(ROOT)
    got = {
        role: tier_selection.resolve(PERSONA, role, inference_provider=provider, project_configuration=config)
        for role in ("primary", "warm_fetched_escape_hatch")
    }
    assert {s.thinking for s in got.values()} == {"enabled"}
    assert got["warm_fetched_escape_hatch"].provider.lower().startswith("anthropic")
    assert got["warm_fetched_escape_hatch"].effort == "high"
    critic = tier_selection.resolve("plan_critic", "primary", inference_provider=provider, project_configuration=config)
    assert got["primary"].effort == critic.effort


def test_ungated_kinds_are_the_closed_pair() -> None:
    assert UNGATED_KINDS == {"fixture", "apply_verdict"}
