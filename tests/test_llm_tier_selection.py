"""Tests for scripts/llm/tier_selection.py and the two contracts it reads."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.llm import tier_selection as ts
from scripts.paths import resolve
from tests.fixtures import litellm_capture as cap
from tests.fixtures import provider_choices

_ROOT = Path(__file__).resolve().parents[1]
_CONTRACTS = ("docs/contracts/inference-provider.yaml", "docs/contracts/project-configuration.yaml")
_PRIMARY_KEY_ROW = "ports.run_persona.litellm.api_key.primary"
_FALLBACK_KEY_ROW = "ports.run_persona.litellm.api_key.warm_fetched_escape_hatch"


@pytest.fixture
def real() -> tuple[dict[str, Any], dict[str, Any]]:
    provider, config = ts.load(_ROOT)
    return copy.deepcopy(provider), copy.deepcopy(config)


def _resolve(pair: tuple[dict[str, Any], dict[str, Any]], persona: str, role: str, **kw: Any) -> ts.Selection:
    return ts.resolve(persona, role, inference_provider=pair[0], project_configuration=pair[1], **kw)


def _tiers(provider: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["role"]: t for t in provider["tier_model"]["tiers"]}


def _models(provider: dict[str, Any]) -> dict[str, Any]:
    return provider["model_id_formats"]["litellm_tier_models"]


def _key_row(config: dict[str, Any], row_id: str) -> dict[str, Any]:
    return next(r for r in config["settings"] if r.get("id") == row_id)


def _same_vendor(provider: dict[str, Any], config: dict[str, Any]) -> None:
    rows = _models(provider)
    for field in ("provider", "models", "default_model"):
        rows["tier_2"][field] = copy.deepcopy(rows["tier_1"][field])
    _key_row(config, _FALLBACK_KEY_ROW)["variable"] = _key_row(config, _PRIMARY_KEY_ROW)["variable"]


def _rows(config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return (
        _key_row(config, "project.capability_class.members")["defaults"]["local"],
        _key_row(config, "project.capability_class.classes")["defaults"]["local"],
    )


def _class_setting(config: dict[str, Any], persona: str, role: str) -> dict[str, Any]:
    members, classes = _rows(config)
    return classes[members[persona]][role]


def test_settings_come_from_capability_class(real) -> None:
    provider, config = real
    assert _resolve(real, "decision_scout", "primary").effort == "low"
    assert _resolve(real, "plan_critic", "primary").effort == "max"
    assert _resolve(real, "plan_critic", "warm_fetched_escape_hatch").effort == "high"
    assert _resolve(real, "code_reviewer", "primary").effort == "high"
    _rows(config)[1]["recall"]["primary"]["effort"] = "high"
    assert _resolve(real, "decision_scout", "primary").effort == "high"


def test_only_the_terraform_plan_reviewer_starts_on_the_claude_role(real) -> None:
    provider, _ = real
    block = provider["model_id_formats"]["litellm_persona_selection"]
    got = {persona: ts.first_role(persona, provider) for persona in block["personas"]}
    assert got.pop("terraform_plan_reviewer") == "warm_fetched_escape_hatch" and set(got.values()) == {"primary"}
    with pytest.raises(ts.TierSelectionError, match="unknown_persona"):
        ts.first_role("ghost", provider)
    block["first_role"]["terraform_plan_reviewer"] = "tier_9"
    with pytest.raises(ts.TierSelectionError, match="unknown_role"):
        ts.first_role("terraform_plan_reviewer", provider)
    block["first_role"] = "warm_fetched_escape_hatch"
    with pytest.raises(ts.TierSelectionError, match="malformed_map"):
        ts.first_role("terraform_plan_reviewer", provider)
    del block["first_role"]
    assert ts.first_role("terraform_plan_reviewer", provider) == "primary"


def test_first_role_refuses_an_unknown_persona_key(real) -> None:
    contract, choices = provider_choices.split(real[0])
    choices["personas"]["terraform_plan_reviewr"] = choices["personas"].pop("terraform_plan_reviewer")
    with pytest.raises(ts.TierSelectionError, match="unknown_persona].*terraform_plan_reviewr"):
        ts.first_role("terraform_plan_reviewer", ts.join(contract, choices))
    named = real[0]["model_id_formats"]["litellm_persona_selection"]["first_role"]
    named["terraform_plan_reviewr"] = named.pop("terraform_plan_reviewer")
    with pytest.raises(ts.TierSelectionError, match=r"unknown_persona_key.*names \['terraform_plan_reviewr'\]"):
        ts.first_role("terraform_plan_reviewer", real[0])


def test_real_tree_resolves_every_persona_and_role(real) -> None:
    provider, config = real
    selections = ts.resolve_all(inference_provider=provider, project_configuration=config)
    assert len(selections) >= 6
    seen = {(s.persona, s.role) for s in selections}
    for persona in ("decision_scout", "plan_critic", "code_reviewer"):
        for role in ("primary", "warm_fetched_escape_hatch"):
            assert (persona, role) in seen
    for s in selections:
        tier = _tiers(provider)[s.role]
        row = _models(provider)[tier["selection_ref"].rsplit(".", 1)[-1]]
        assert s.model == row["default_model"]
        assert s.thinking == _class_setting(config, s.persona, s.role)["thinking"]
        assert s.effort == _class_setting(config, s.persona, s.role)["effort"]
        assert s.billing_shape == tier["billing_shape"]
        assert s.cold_start_assertion == tier["cold_start_assertion"]
        assert s.env_name == _key_row(config, ts._ENV_ROW_PREFIX + s.role)["variable"]


def test_end_user_resolves_primary_alone(real) -> None:
    provider, config = real
    selections = ts.resolve_all(inference_provider=provider, project_configuration=config, credential_holder="end_user")
    assert selections and {s.role for s in selections} == {"primary"}
    with pytest.raises(ts.TierSelectionError, match="end_user_primary_only"):
        _resolve(real, "decision_scout", "warm_fetched_escape_hatch", credential_holder="end_user")


def test_unknown_role_refused(real) -> None:
    with pytest.raises(ts.TierSelectionError, match="unknown_role"):
        _resolve(real, "decision_scout", "aggregator")


def test_unknown_persona_refused(real) -> None:
    with pytest.raises(ts.TierSelectionError, match="unknown_persona"):
        _resolve(real, "nobody", "primary")


def test_credential_holder_outside_vocabulary_refused(real) -> None:
    with pytest.raises(ts.TierSelectionError, match="credential_holder_vocabulary"):
        _resolve(real, "decision_scout", "primary", credential_holder="stranger")


def test_deferred_tier_refused(real) -> None:
    tier = _tiers(real[0])["primary"]
    tier["state"] = "Deferred"
    tier["cold_start_assertion"] = "not_applicable"
    with pytest.raises(ts.TierSelectionError, match="tier_not_committed"):
        _resolve(real, "decision_scout", "primary")


def test_missing_tier_row_refused(real) -> None:
    real[0]["tier_model"]["tiers"] = [t for t in real[0]["tier_model"]["tiers"] if t["role"] != "primary"]
    with pytest.raises(ts.TierSelectionError, match="tier_not_committed"):
        _resolve(real, "decision_scout", "primary")


def test_default_model_missing_refused(real) -> None:
    del _models(real[0])["tier_1"]["default_model"]
    with pytest.raises(ts.TierSelectionError, match="tier_models_row"):
        _resolve(real, "decision_scout", "primary")


def test_default_model_not_in_models_refused(real) -> None:
    _models(real[0])["tier_1"]["models"] = ["other/model"]
    with pytest.raises(ts.TierSelectionError, match="tier_models_row"):
        _resolve(real, "decision_scout", "primary")


def test_mixed_prefixes_refused(real) -> None:
    row = _models(real[0])["tier_1"]
    row["models"] = [row["default_model"], "other/model"]
    with pytest.raises(ts.TierSelectionError, match="tier_models_row"):
        _resolve(real, "decision_scout", "primary")


def test_retired_provider_refused(real) -> None:
    provider, config = real
    row = _models(provider)["tier_2"]
    prefix = row["default_model"].split("/", 1)[0]
    provider["retired_providers"].append({"id": prefix, "reason": "test"})
    with pytest.raises(ts.TierSelectionError, match=r"2\(a\) retired_provider"):
        _resolve(real, "decision_scout", "warm_fetched_escape_hatch")


def test_provider_prefix_mismatch_refused(real) -> None:
    _models(real[0])["tier_1"]["provider"] = "Elsewhere-direct"
    with pytest.raises(ts.TierSelectionError, match="provider_prefix_mismatch"):
        _resolve(real, "decision_scout", "primary")


def test_same_vendor_refused(real) -> None:
    _same_vendor(*real)
    with pytest.raises(ts.TierSelectionError, match=r"2\(b\) vendor_independence"):
        _resolve(real, "decision_scout", "primary")


def test_primary_billing_shape_refused(real) -> None:
    tier = _tiers(real[0])["primary"]
    tier["billing_shape"] = "fixed_non_rollover_allowance"
    tier["cold_start_assertion"] = "remaining_allowance"
    with pytest.raises(ts.TierSelectionError, match=r"2\(d\) primary_billing_shape"):
        _resolve(real, "decision_scout", "primary")


def test_local_billing_shape_refused(real) -> None:
    _tiers(real[0])["warm_fetched_escape_hatch"]["billing_shape"] = "local"
    with pytest.raises(ts.TierSelectionError, match="local_billing_shape"):
        _resolve(real, "decision_scout", "warm_fetched_escape_hatch")


def test_unknown_billing_shape_refused(real) -> None:
    tier = _tiers(real[0])["warm_fetched_escape_hatch"]
    tier["billing_shape"] = "prepaid"
    del tier["cold_start_assertion"]
    with pytest.raises(ts.TierSelectionError, match="clause4 billing_shape.*'prepaid' has no cold-start assertion"):
        _resolve(real, "decision_scout", "warm_fetched_escape_hatch")


def test_cold_start_assertion_refused(real) -> None:
    _tiers(real[0])["warm_fetched_escape_hatch"]["cold_start_assertion"] = "credential_liveness"
    with pytest.raises(ts.TierSelectionError, match="clause4 cold_start_assertion"):
        _resolve(real, "decision_scout", "warm_fetched_escape_hatch")


def test_persona_missing_role_refused(real) -> None:
    members, classes = _rows(real[1])
    del classes[members["plan_critic"]]["primary"]
    with pytest.raises(ts.TierSelectionError, match="capability_class"):
        _resolve(real, "plan_critic", "primary")


@pytest.mark.parametrize("key", ["thinking", "effort"])
def test_setting_outside_vocabulary_refused(real, key: str) -> None:
    members, classes = _rows(real[1])
    classes[members["plan_critic"]]["primary"][key] = "bogus"
    with pytest.raises(ts.TierSelectionError, match="persona_settings"):
        _resolve(real, "plan_critic", "primary")


@pytest.mark.parametrize(
    "mutate", ["no_members_row", "member_missing", "member_non_string", "class_missing", "personas_non_string"]
)
def test_capability_class_refusals(real, mutate: str) -> None:
    provider, config = real
    members, classes = _rows(config)
    if mutate == "no_members_row":
        config["settings"] = [r for r in config["settings"] if r.get("id") != "project.capability_class.members"]
    elif mutate == "member_missing":
        del members["plan_critic"]
    elif mutate == "member_non_string":
        members["plan_critic"] = ["reason"]
    elif mutate == "class_missing":
        del classes["reason"]
    else:
        provider["model_id_formats"]["litellm_persona_selection"]["personas"].append(7)
    with pytest.raises(ts.TierSelectionError, match="capability_class"):
        _resolve(real, "plan_critic", "primary")


def test_member_row_alone_does_not_admit_a_persona(real) -> None:
    _rows(real[1])[0]["recon"] = "recall"
    with pytest.raises(ts.TierSelectionError, match="unknown_persona"):
        _resolve(real, "recon", "primary")


def _findings(real) -> list[str]:
    return ts.capability_class_findings(real[0], real[1], ["implement_agent", "plan_agent", "code_reviewer"])


def test_real_tree_has_no_capability_class_findings(real) -> None:
    assert _findings(real) == []


def _drop_row(real) -> None:
    real[1]["settings"] = [r for r in real[1]["settings"] if r.get("id") != "project.capability_class.classes"]


def _cloud_differs(real) -> None:
    _key_row(real[1], "project.capability_class.members")["defaults"]["cloud"] = {}


def _unknown_class(real) -> None:
    _rows(real[1])[0]["recon"] = "bogus"


def _extra_class(real) -> None:
    _rows(real[1])[1]["bogus"] = copy.deepcopy(_rows(real[1])[1]["recall"])


def _extra_role_key(real) -> None:
    _rows(real[1])[1]["recall"]["extra"] = {}


def _extra_setting_key(real) -> None:
    _rows(real[1])[1]["recall"]["primary"]["model"] = "x"


def _bad_effort(real) -> None:
    _rows(real[1])[1]["recall"]["primary"]["effort"] = "bogus"


def _bad_model(real) -> None:
    _rows(real[1])[1]["recall"]["claude_code_model"] = "gpt"


def _no_member(real) -> None:
    del _rows(real[1])[0]["decision_scout"]


def _rule_a_same_class(real) -> None:
    _rows(real[1])[0]["plan_critic"] = "recall"


def _rule_a_inverted(real) -> None:
    members = _rows(real[1])[0]
    members["plan_critic"], members["decision_scout"] = "recall", "reason"


def _non_mapping_entry(real) -> None:
    _rows(real[1])[1]["recall"] = "oops"


def _non_mapping_role(real) -> None:
    _rows(real[1])[1]["recall"]["primary"] = "oops"


def _non_mapping_defaults(real) -> None:
    _key_row(real[1], "project.capability_class.classes")["defaults"] = "oops"


def _non_string_member(real) -> None:
    _rows(real[1])[0]["recon"] = 5


def _non_string_persona(real) -> None:
    real[0]["model_id_formats"]["litellm_persona_selection"]["personas"].append(["x"])


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (_drop_row, "is missing"),
        (_cloud_differs, "differs from defaults.cloud"),
        (_unknown_class, "which the classes row lacks"),
        (_extra_class, "outside capability_class.values"),
        (_extra_role_key, "not primary or warm_fetched_escape_hatch"),
        (_extra_setting_key, "not thinking or effort"),
        (_bad_effort, "outside the vocabulary"),
        (_bad_model, "claude_code_model_values"),
        (_no_member, "has no member row"),
        (_rule_a_same_class, "rule (a)"),
        (_rule_a_inverted, "rule (a)"),
        (_non_mapping_entry, "is not a mapping"),
        (_non_mapping_role, "is not a mapping"),
        (_non_mapping_defaults, "is not a mapping"),
        (_non_string_member, "non-string class"),
        (_non_string_persona, "is not a string"),
    ],
)
def test_capability_class_findings(real, mutate, fragment: str) -> None:
    mutate(real)
    assert any(fragment in f for f in _findings(real))


def test_missing_api_key_row_refused(real) -> None:
    real[1]["settings"] = [r for r in real[1]["settings"] if r.get("id") != _PRIMARY_KEY_ROW]
    with pytest.raises(ts.TierSelectionError, match="api_key_row"):
        _resolve(real, "decision_scout", "primary")


def test_wrong_env_name_refused(real) -> None:
    _key_row(real[1], _PRIMARY_KEY_ROW)["variable"] = "WRONG_VARIABLE"
    with pytest.raises(ts.TierSelectionError, match="api_key_row"):
        _resolve(real, "decision_scout", "primary")


@pytest.mark.parametrize("missing", [0, 1])
def test_load_missing_file_names_path(tmp_path: Path, missing: int) -> None:
    for i, rel in enumerate(_CONTRACTS):
        if i != missing:
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(_ROOT / rel, tmp_path / rel)
    with pytest.raises(ts.TierSelectionError, match=_CONTRACTS[missing].rsplit("/", 1)[-1]):
        ts.load(tmp_path)


def test_load_unparseable_file_names_path(tmp_path: Path) -> None:
    for rel in _CONTRACTS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_ROOT / rel, tmp_path / rel)
    (tmp_path / _CONTRACTS[1]).write_text("a: [unclosed\n", encoding="utf-8")
    with pytest.raises(ts.TierSelectionError, match="project-configuration.yaml"):
        ts.load(tmp_path)


def test_cli_check_real_tree(capsys: pytest.CaptureFixture[str]) -> None:
    assert ts.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "decision_scout primary " in out
    assert out.rstrip().endswith("TIER-SELECTION OK")


def test_cli_check_same_vendor_fixture(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    provider, config = ts.load(_ROOT)
    _same_vendor(provider, config)
    cap.contracts_copy(tmp_path)
    provider_choices.write(tmp_path, provider)
    (tmp_path / _CONTRACTS[1]).write_text(yaml.safe_dump(config), encoding="utf-8")
    assert ts.main(["--check", "--root", str(tmp_path)]) == 1
    assert "2(b) vendor_independence" in capsys.readouterr().out


def test_module_runs_as_main(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import runpy

    monkeypatch.setattr("sys.argv", ["tier_selection", "--check"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("scripts.llm.tier_selection", run_name="__main__")
    assert exit_info.value.code == 0
    assert "TIER-SELECTION OK" in capsys.readouterr().out


def test_load_non_mapping_file_names_path(tmp_path: Path) -> None:
    for rel in _CONTRACTS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_ROOT / rel, tmp_path / rel)
    (tmp_path / _CONTRACTS[0]).write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ts.TierSelectionError, match="inference-provider.yaml"):
        ts.load(tmp_path)


def test_load_capability_reads_the_project_file_and_refuses_an_unusable_one(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    built_in = ts.load_capability(root)
    members = {**built_in.members, "plan_critic": built_in.members["decision_scout"]}
    settings = resolve(root, release_root=root).project_file
    body = yaml.safe_load(settings.read_text(encoding="utf-8"))
    body.setdefault("project", {})["capability_class"] = {"members": members}
    settings.write_text(yaml.safe_dump(body), encoding="utf-8")
    assert ts.load_capability(root) == ts.Capability(members, built_in.classes)
    assert members != built_in.members

    settings.write_text("schema_version: 1\nproject: {capability_class: {members: []}}\n", encoding="utf-8")
    with pytest.raises(ts.TierSelectionError, match="cannot read the capability class settings"):
        ts.load_capability(root)
    settings.unlink()
    with pytest.raises(ts.TierSelectionError, match="cannot read the capability class settings"):
        ts.load_capability(root)


def test_load_capability_names_a_clone_file_that_sets_a_class(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    root = cap.contracts_copy(tmp_path)
    built_in = ts.load_capability(root)
    assert [o.split(" from ")[1] for o in built_in.origins] == ["built_in_default (registry)"] * 2
    assert not caplog.records
    clone = resolve(root, release_root=root).runtime_root / "config.yaml"
    clone.parent.mkdir(parents=True)
    members = {**built_in.members, "plan_critic": built_in.members["decision_scout"]}
    body = {"schema_version": 1, "project": {"capability_class": {"members": members}}}
    clone.write_text(yaml.safe_dump(body), encoding="utf-8")
    loaded = ts.load_capability(root)
    assert loaded.members == members
    assert loaded.origins[0] == f"project.capability_class.members from clone_file ({clone})"
    assert [r.levelname for r in caplog.records] == ["WARNING"] and str(clone) in caplog.text


def test_join_refuses_each_misfit_and_load_a_contract_that_holds_the_choices(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    joined, _ = ts.load(root)
    contract, choices = provider_choices.split(joined)
    assert ts.join(joined, {}) is joined
    body = {"ports": {"run_persona": {"litellm": {**choices, "other": 1}}}}
    assert ts.choices_in(body) == choices and ts.choices_in({}) == {}
    for bad, words in (
        ({"model": []}, "model is not a mapping"),
        ({"model": {"nobody": {}}}, "not a tier role"),
        ({"personas": []}, "personas is not a mapping"),
        ({"personas": {"plan_critic": "nobody"}}, "a first role outside"),
        ({"model": {"primary": "x"}}, "takes text for"),
        ({"model": {"primary": {"note": "x"}}}, r"names \['note'\]; its fields are"),
        ({"model": {"primary": {"billing_shape": "free"}}}, "billing_shape 'free' is not in"),
    ):
        with pytest.raises(ts.TierSelectionError, match=words):
            ts.join(contract, {**choices, **bad})
    assert ts.join(contract, {})["model_id_formats"]["litellm_tier_models"] == {}
    text = yaml.safe_dump(joined, sort_keys=False)
    (root / ts._INFERENCE_PROVIDER).write_text(text, encoding="utf-8")
    with pytest.raises(ts.TierSelectionError, match="they are project settings"):
        ts.load(root)
    (root / ts._INFERENCE_PROVIDER).write_text(yaml.safe_dump(contract), encoding="utf-8")
    provider_choices.set_choices(root, {"personas": {}})
    with pytest.raises(ts.TierSelectionError, match="litellm.model: no value"):
        ts.load(root)
