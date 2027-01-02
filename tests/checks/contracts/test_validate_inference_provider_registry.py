"""Tests for validate_inference_provider_registry() -- PLAN-class-d-contract-enforcers.

Covers: green path against a fixture matching model_registry.py, a provider-drift red path, a
retired/valid-overlap red path, ABSENT/EMPTY valid_providers red paths, a missing-file red path,
and a malformed-YAML red path.
"""

from __future__ import annotations

import ast
import inspect
import shutil
from pathlib import Path

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.contracts import validate_inference_provider_registry as check_module
from scripts.checks.contracts.validate_inference_provider_registry import (
    UNRESOLVED_MEMBERS,
    validate_inference_provider_registry,
)
from scripts.llm import model_registry, tier_selection
from scripts.ops_portal.source_registry import part_rels
from scripts.personas import persona_index
from tests.fixtures import provider_choices

_CONTRACT_NAME = "inference-provider.yaml"

_VALID_RETIRED = [{"id": "bedrock", "reason": "RETIRED"}, {"id": "copilot-sdk", "reason": "RETIRED"}]


def _write_contract(contracts_dir: Path, valid_providers: list, default: str, retired: list) -> None:
    doc = {
        "provider_defaults": {"executor_path": {"valid_providers": valid_providers, "default": default}},
        "retired_providers": retired,
    }
    (contracts_dir / _CONTRACT_NAME).write_text(yaml.dump(doc), encoding="utf-8")


class TestGreenPath:
    def test_matching_registry_passes(self, tmp_path: Path) -> None:
        _write_contract(
            tmp_path,
            list(model_registry._VALID_PROVIDERS),
            model_registry._DEFAULT_EXECUTOR_PROVIDER,
            _VALID_RETIRED,
        )

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert failed == []


class TestProviderDrift:
    def test_divergent_valid_providers_fails(self, tmp_path: Path) -> None:
        _write_contract(tmp_path, ["gemini", "bedrock"], "gemini", _VALID_RETIRED)

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("declares valid_providers=" in f for f in failed)

    def test_divergent_default_fails(self, tmp_path: Path) -> None:
        _write_contract(tmp_path, list(model_registry._VALID_PROVIDERS), "bedrock", _VALID_RETIRED)

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert failed != []


class TestRetiredValidOverlap:
    def test_retired_provider_also_valid_fails(self, tmp_path: Path) -> None:
        _write_contract(
            tmp_path,
            list(model_registry._VALID_PROVIDERS),
            model_registry._DEFAULT_EXECUTOR_PROVIDER,
            [{"id": "gemini", "reason": "should not be retired and valid"}],
        )

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("retired_providers overlap valid providers" in f for f in failed)


class TestAbsentEmptyTarget:
    def test_missing_provider_defaults_fails(self, tmp_path: Path) -> None:
        doc = {"retired_providers": _VALID_RETIRED}
        (tmp_path / _CONTRACT_NAME).write_text(yaml.dump(doc), encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("missing or empty top-level 'provider_defaults'" in f for f in failed)

    def test_missing_retired_providers_fails(self, tmp_path: Path) -> None:
        doc = {
            "provider_defaults": {
                "executor_path": {"valid_providers": list(model_registry._VALID_PROVIDERS), "default": "gemini"}
            }
        }
        (tmp_path / _CONTRACT_NAME).write_text(yaml.dump(doc), encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("missing or empty top-level 'retired_providers'" in f for f in failed)

    def test_empty_valid_providers_fails(self, tmp_path: Path) -> None:
        doc = {"provider_defaults": {"executor_path": {"valid_providers": [], "default": "gemini"}}}
        (tmp_path / _CONTRACT_NAME).write_text(yaml.dump(doc), encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("missing a non-empty valid_providers list or default string" in f for f in failed)


class TestMissingFile:
    def test_missing_contract_file_fails(self, tmp_path: Path) -> None:
        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("not found" in f for f in failed)


class TestMalformedYaml:
    def test_malformed_yaml_fails(self, tmp_path: Path) -> None:
        (tmp_path / _CONTRACT_NAME).write_text("provider_defaults: [unterminated", encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("could not read/parse" in f for f in failed)

    def test_non_mapping_yaml_fails(self, tmp_path: Path) -> None:
        (tmp_path / _CONTRACT_NAME).write_text("- a\n- b\n", encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert any("is not a YAML mapping" in f for f in failed)


class TestWiring:
    def test_wiring_registered_in_pre_and_full(self) -> None:
        pre_names = {step.name for step in registry.pre_sequence() if step.kind == "check"}
        full_names = {step.name for step in registry.full_sequence() if step.kind == "check"}

        assert "validate_inference_provider_registry" in pre_names
        assert "validate_inference_provider_registry" in full_names

    def test_wiring_resolves_via_registry(self) -> None:
        resolved = registry.resolve("validate_inference_provider_registry")

        assert callable(resolved)
        assert resolved is validate_inference_provider_registry


class TestPassLineOutput:
    """The PASS summary is the ONLY test-observable consequence of the `len(failed) ==
    error_count_before` accounting branch (registry.examined() runs unconditionally above it)."""

    def test_clean_fixture_prints_the_pass_line(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _write_contract(
            tmp_path,
            list(model_registry._VALID_PROVIDERS),
            model_registry._DEFAULT_EXECUTOR_PROVIDER,
            _VALID_RETIRED,
        )

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert failed == []
        out = capsys.readouterr().out
        expected = "  PASS: inference-provider.yaml provider_defaults and retired_providers agree with model_registry.py."
        assert expected in out


_REAL_CONTRACTS = Path(__file__).resolve().parents[3] / "docs" / "contracts"
_PROJECT_CONFIG_NAME = "project-configuration.yaml"
_FILES = "packages/ontheloop-py/src/ontheloop/paths/files.yaml"
_SETTINGS = "ontheloop/project.yaml"


def _copy_real_contracts(target: Path) -> Path:
    contracts = target / "docs" / "contracts"
    contracts.mkdir(parents=True)
    for name in (_CONTRACT_NAME, _PROJECT_CONFIG_NAME, "executor-personas.yaml"):
        shutil.copy(_REAL_CONTRACTS / name, contracts / name)
    for registry_rel in (*part_rels(), persona_index.rels()[1]):
        (target / registry_rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_REAL_CONTRACTS.parents[1] / registry_rel, target / registry_rel)
    (target / _FILES).parent.mkdir(parents=True)
    shutil.copy(_REAL_CONTRACTS.parents[1] / _FILES, target / _FILES)
    shutil.copy(_REAL_CONTRACTS.parents[1] / _SETTINGS, target / _SETTINGS)
    return contracts


class TestTierSelectionLeg:
    def test_real_contracts_pass_and_print_second_pass_line(self, capsys: pytest.CaptureFixture[str]) -> None:
        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=_REAL_CONTRACTS)

        assert failed == []
        out = capsys.readouterr().out
        assert "  PASS: tier selection resolves " in out
        assert " persona-role pairs." in out

    def test_copies_of_real_contracts_pass(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=contracts)

        assert failed == []

    def test_same_vendor_fixture_fails_naming_rule(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        contracts = _copy_real_contracts(tmp_path)
        provider, config = tier_selection.load(tmp_path)
        rows = provider["model_id_formats"]["litellm_tier_models"]
        for field in ("provider", "models", "default_model"):
            rows["tier_2"][field] = rows["tier_1"][field]
        by_id = {r["id"]: r for r in config["settings"]}
        by_id["ports.run_persona.litellm.api_key.warm_fetched_escape_hatch"]["variable"] = by_id[
            "ports.run_persona.litellm.api_key.primary"
        ]["variable"]
        provider_choices.write(tmp_path, provider)
        (contracts / _PROJECT_CONFIG_NAME).write_text(yaml.safe_dump(config), encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=contracts)

        assert any("2(b) vendor_independence" in f for f in failed)
        assert "PASS" not in capsys.readouterr().out

    def test_a_choice_for_no_known_persona_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        joined, _ = tier_selection.load(tmp_path)
        joined["model_id_formats"]["litellm_persona_selection"]["personas"].append("nobody")
        provider_choices.write(tmp_path, joined)
        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=contracts)
        assert any("ports.run_persona.litellm.personas names 'nobody', which is no persona id" in f for f in failed)

    def test_the_tier_leg_judges_the_contracts_dir_it_was_given(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        other = shutil.copytree(contracts, tmp_path / "docs" / "other")
        doc = yaml.safe_load((other / _CONTRACT_NAME).read_text(encoding="utf-8"))
        doc["tier_model"]["tiers"] = []
        (other / _CONTRACT_NAME).write_text(yaml.safe_dump(doc), encoding="utf-8")
        assert _run(contracts) == []
        (finding,) = _run(other)
        assert str(other) in finding and "is not a project's docs/contracts" in finding

    def test_uses_public_loader(self) -> None:
        tree = ast.parse(inspect.getsource(check_module))
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and ast.unparse(n.value) == "tier_selection"}
        assert "load_one" in used and not {name for name in used if name.startswith("_")}

    def test_a_tree_with_no_project_file_is_refused_by_the_tier_leg(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        (tmp_path / _SETTINGS).unlink()
        assert any("tier selection refused" in f for f in _run(contracts))

    def test_missing_project_configuration_fails_naming_file(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        (contracts / _PROJECT_CONFIG_NAME).unlink()

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=contracts)

        assert any(_PROJECT_CONFIG_NAME in f for f in failed)

    def test_unparseable_project_configuration_fails_naming_file(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        (contracts / _PROJECT_CONFIG_NAME).write_text("a: [unclosed\n", encoding="utf-8")

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=contracts)

        assert any(_PROJECT_CONFIG_NAME in f for f in failed)

    def test_fixture_without_tier_model_prints_no_second_line(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _write_contract(
            tmp_path,
            list(model_registry._VALID_PROVIDERS),
            model_registry._DEFAULT_EXECUTOR_PROVIDER,
            _VALID_RETIRED,
        )

        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=tmp_path)

        assert failed == []
        assert "tier selection resolves" not in capsys.readouterr().out


def test_local_server_rows_state_how_credential_holder_applies() -> None:
    """Decision 234 clause 4: a self-hosted server may hold no credential, so the axes say how they read for it."""
    path = Path(__file__).resolve().parents[3] / "docs" / "contracts" / _CONTRACT_NAME
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    axes = doc["vocabulary"]["axes"]
    holders = axes["credential_holder"]
    assert "end_user" in holders["values"]
    meaning = " ".join(holders["reserved_meaning"].split())
    assert "litellm_local_servers" in meaning and "whether or not the server takes a key" in meaning

    rows = doc["model_id_formats"]["litellm_local_servers"]
    assert set(rows) == {"ollama", "vllm"}
    for name, phrase in (("ollama", "no key by default"), ("vllm", "--api-key")):
        notes = " ".join(rows[name]["notes"].split())
        assert rows[name]["credential_holder"] == "end_user", name
        assert "end_user" in notes and phrase in notes, name
        assert "billing_shape local" in notes and "no tier role" in notes, name

    shape = axes["billing_shape"]
    assert "local" in shape["values_ref"] or "local" in doc["tier_model"]["billing_shape_vocabulary"]
    assert "local" in " ".join(shape["reserved_meaning"].split())
    assert "local never names a local adapter" in " ".join(shape["do_not_use_for"].split())

    failed: list[str] = []
    validate_inference_provider_registry(failed, contracts_dir=path.parent)
    assert failed == []


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _run(contracts: Path) -> list[str]:
    failed: list[str] = []
    validate_inference_provider_registry(failed, contracts_dir=contracts)
    return failed


def _config_row(config: dict, row_id: str) -> dict:
    return next(r for r in config["settings"] if r.get("id") == row_id)


class TestCapabilityClass:
    def _edit(self, contracts: Path, name: str, fn) -> None:
        doc = _load(contracts / name)
        fn(doc)
        (contracts / name).write_text(yaml.safe_dump(doc), encoding="utf-8")

    def test_real_tree_passes(self) -> None:
        assert _run(_REAL_CONTRACTS) == []

    def test_copy_passes(self, tmp_path: Path) -> None:
        assert _run(_copy_real_contracts(tmp_path)) == []

    def test_registry_persona_with_no_member_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)

        def drop(c: dict) -> None:
            members = _config_row(c, "project.capability_class.members")["defaults"]
            del members["local"]["implement_agent"], members["cloud"]["implement_agent"]

        self._edit(contracts, _PROJECT_CONFIG_NAME, drop)
        assert any("implement_agent has no member row" in f for f in _run(contracts))

    def test_persona_of_the_projects_own_part_needs_a_member_row(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)

        def drop(c: dict) -> None:
            members = _config_row(c, "project.capability_class.members")["defaults"]
            del members["local"]["canary_persona"], members["cloud"]["canary_persona"]

        self._edit(contracts, _PROJECT_CONFIG_NAME, drop)
        self._edit(
            tmp_path,
            _SETTINGS,
            lambda p: p["ports"]["run_persona"]["litellm"]["personas"].pop("canary_persona"),
        )
        assert any("persona canary_persona has no member row" in f for f in _run(contracts))

    def test_rule_a_breach_fails_and_tier_leg_refusal_still_reports(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)

        def breach(c: dict) -> None:
            members = _config_row(c, "project.capability_class.members")["defaults"]
            members["local"]["plan_critic"] = members["cloud"]["plan_critic"] = "recall"

        self._edit(contracts, _PROJECT_CONFIG_NAME, breach)
        self._edit(contracts, _CONTRACT_NAME, lambda p: p["tier_model"]["tiers"].pop(0))
        failed = _run(contracts)
        assert any("rule (a)" in f for f in failed)
        assert any("tier selection refused" in f for f in failed)

    def test_contract_alone_with_no_personas_list_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        (tmp_path / persona_index.rels()[1]).unlink()
        (contracts / "executor-personas.yaml").write_text("personas: 3\n", encoding="utf-8")
        assert any("executor-personas.yaml has no personas list" in f for f in _run(contracts))

    @staticmethod
    def _project_file(tmp_path: Path, contracts: Path) -> Path:
        target = tmp_path / _load(tmp_path / _FILES)["files"]["project_file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def test_project_file_key_fails_while_current_home_null(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        target = self._project_file(tmp_path, contracts)
        target.write_text("project: {capability_class: {}}\n", encoding="utf-8")
        assert any(target.name in f and "current_home is null" in f for f in _run(contracts))

    def test_project_file_path_read_from_files_key(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._edit(tmp_path, _FILES, lambda c: c["files"].update(project_file="cfg/settings.yaml"))
        (tmp_path / "cfg").mkdir()
        (tmp_path / "cfg" / "settings.yaml").write_text("project: {capability_class: {}}\n", encoding="utf-8")
        assert any("cfg/settings.yaml" in f and "current_home is null" in f for f in _run(contracts))

    @pytest.mark.parametrize("files", [None, "x.yaml", {"project_file": ""}, {"project_file": 1}])
    def test_missing_files_project_file_is_a_finding(self, tmp_path: Path, files: object) -> None:
        contracts = _copy_real_contracts(tmp_path)

        def put(c: dict) -> None:
            if files is None:
                del c["files"]
            else:
                c["files"] = files

        self._edit(tmp_path, _FILES, put)
        assert any("files.project_file" in f and "missing or not a relative path" in f for f in _run(contracts))

    def test_unparseable_and_non_mapping_project_file_fail(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        platform = self._project_file(tmp_path, contracts)
        platform.write_text("a: [unclosed\n", encoding="utf-8")
        assert any(platform.name in f and "could not be read" in f for f in _run(contracts))
        platform.write_text("- a\n", encoding="utf-8")
        assert any(platform.name in f and "not a YAML mapping" in f for f in _run(contracts))
        platform.write_text((_REAL_CONTRACTS.parents[1] / _SETTINGS).read_text(encoding="utf-8"), encoding="utf-8")
        assert _run(contracts) == []

    @pytest.mark.parametrize("mode", ["absent", "unparseable", "no_list", "bad_entry"])
    def test_executor_personas_problems_fail_naming_the_file(self, tmp_path: Path, mode: str) -> None:
        contracts = _copy_real_contracts(tmp_path)
        target = contracts / "executor-personas.yaml"
        if mode == "absent":
            target.unlink()
        elif mode == "unparseable":
            target.write_text("a: [unclosed\n", encoding="utf-8")
        elif mode == "no_list":
            target.write_text("personas: 3\n", encoding="utf-8")
        else:
            doc = _load(target)
            doc["personas"].append({"name": "x"})
            target.write_text(yaml.safe_dump(doc), encoding="utf-8")
        assert any("executor-personas.yaml" in f for f in _run(contracts))

    def test_non_mapping_shapes_become_findings(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)

        def shapes(c: dict) -> None:
            classes = _config_row(c, "project.capability_class.classes")["defaults"]
            for side in ("local", "cloud"):
                classes[side]["recall"]["primary"] = "oops"
                classes[side]["build"] = "oops"
                classes[side]["reason"]["extra"] = {}
                classes[side]["consult"]["primary"]["model"] = "x"
            members = _config_row(c, "project.capability_class.members")["defaults"]
            members["local"]["recon"] = members["cloud"]["recon"] = 5

        self._edit(contracts, _PROJECT_CONFIG_NAME, shapes)
        failed = _run(contracts)
        for fragment in (
            "is not a mapping",
            "not primary or warm_fetched_escape_hatch",
            "not thinking or effort",
            "non-string class",
        ):
            assert any(fragment in f for f in failed), fragment

    def test_absent_block_and_duplicate_values_fail(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._edit(contracts, _CONTRACT_NAME, lambda p: p.pop("capability_class"))
        assert any("no capability_class mapping" in f for f in _run(contracts))
        contracts2 = _copy_real_contracts(tmp_path / "two")
        self._edit(contracts2, _CONTRACT_NAME, lambda p: p["capability_class"]["values"].append("recall"))
        assert any("capability_class.values" in f for f in _run(contracts2))

    def test_unparseable_project_configuration_and_platform_free_tree_fail(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        (contracts / _PROJECT_CONFIG_NAME).write_text("a: [unclosed\n", encoding="utf-8")
        assert any("capability_class leg" in f and _PROJECT_CONFIG_NAME in f for f in _run(contracts))

    def test_missing_project_configuration_reports_and_executor_checks_still_run(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        (contracts / _PROJECT_CONFIG_NAME).unlink()
        (contracts / "executor-personas.yaml").unlink()
        failed = [f for f in _run(contracts) if "capability_class leg" in f]
        assert any(_PROJECT_CONFIG_NAME in f for f in failed)
        assert any("executor-personas.yaml" in f for f in failed)

    def test_rule_a_scout_above_critic_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)

        def invert(c: dict) -> None:
            members = _config_row(c, "project.capability_class.members")["defaults"]
            for side in ("local", "cloud"):
                members[side]["plan_critic"], members[side]["decision_scout"] = "recall", "reason"

        self._edit(contracts, _PROJECT_CONFIG_NAME, invert)
        assert any("rule (a)" in f for f in _run(contracts))


class TestMemberKeysResolve:
    """Each project.capability_class.members key names a persona id or a live source-registry id (rec-6111)."""

    @staticmethod
    def _run(contracts: Path) -> list[str]:
        failed: list[str] = []
        validate_inference_provider_registry(failed, contracts_dir=contracts)
        return failed

    @staticmethod
    def _edit_members(contracts: Path, add: tuple[str, ...] = (), drop: tuple[str, ...] = ()) -> None:
        path = contracts / _PROJECT_CONFIG_NAME
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        row = next(r for r in data["settings"] if r.get("id") == "project.capability_class.members")
        for side in ("local", "cloud"):
            members = row["defaults"][side]
            for name in add:
                members[name] = members["plan_critic"]
            for name in drop:
                del members[name]
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    @staticmethod
    def _registry_path(contracts: Path) -> Path:
        return contracts.parent.parent / part_rels()[0]

    def _register(self, contracts: Path, entry: dict) -> None:
        path = self._registry_path(contracts)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["entries"].append(entry)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def test_unknown_member_key_fails_by_name(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._edit_members(contracts, add=("ghost-agent",))

        failed = self._run(contracts)

        assert any("member ghost-agent is neither a persona id nor a live id in the source registry" in f for f in failed)

    def test_legacy_member_key_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._edit_members(contracts, add=("implement-session",))

        failed = self._run(contracts)

        assert any("member implement-session is neither" in f for f in failed)

    def test_dropped_unresolved_name_is_stale(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._edit_members(contracts, drop=("consult",))

        assert any("delete consult from UNRESOLVED_MEMBERS" in f for f in self._run(contracts))

    def test_registered_unresolved_name_is_stale(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._register(contracts, {"canonical_id": "recon"})

        assert any("delete recon from UNRESOLVED_MEMBERS" in f for f in self._run(contracts))

    def test_absent_registry_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._registry_path(contracts).unlink()

        assert any("source_registry.yaml could not be read or parsed" in f for f in self._run(contracts))

    def test_unparseable_registry_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._registry_path(contracts).write_text("entries: [unclosed\n", encoding="utf-8")

        assert any("source_registry.yaml could not be read or parsed" in f for f in self._run(contracts))

    def test_undecodable_registry_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._registry_path(contracts).write_bytes(b"\xff\xfe")

        assert any("source_registry.yaml could not be read or parsed" in f for f in self._run(contracts))

    def test_registry_without_an_entries_list_fails(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        self._registry_path(contracts).write_text("entries: nope\n", encoding="utf-8")

        assert any("source_registry.yaml has no entries list" in f for f in self._run(contracts))

    def test_missing_members_row_adds_no_member_finding(self, tmp_path: Path) -> None:
        contracts = _copy_real_contracts(tmp_path)
        path = contracts / _PROJECT_CONFIG_NAME
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["settings"] = [r for r in data["settings"] if r.get("id") != "project.capability_class.members"]
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

        failed = self._run(contracts)

        assert any("row project.capability_class.members is missing" in f for f in failed)
        assert not any("UNRESOLVED_MEMBERS" in f for f in failed)

    def test_unresolved_list_only_shrinks_from_the_three_names(self) -> None:
        assert set(UNRESOLVED_MEMBERS) <= {"audit_executor", "consult", "recon"}

    def test_this_repository_passes(self) -> None:
        assert self._run(_REAL_CONTRACTS) == []
