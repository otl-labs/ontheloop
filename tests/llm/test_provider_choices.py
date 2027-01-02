"""The project's provider choices joined to the contract (rec-7810)."""

from __future__ import annotations

import copy
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.llm import tier_selection as ts
from scripts.paths import resolve
from scripts.personas import keyed_run
from tests.fixtures import litellm_capture as cap
from tests.fixtures import provider_choices

ROOT = Path(__file__).resolve().parents[2]


def _parts() -> tuple[dict[str, Any], dict[str, Any]]:
    contract, project = (yaml.safe_load((ROOT / provider_choices.FILES[n]).read_text(encoding="utf-8")) for n in (0, 2))
    return contract, ts.choices_in(project)


def test_joining_and_splitting_are_each_others_reverse() -> None:
    contract, choices = _parts()
    assert set(choices) == {"model", "personas"}
    before = copy.deepcopy((contract, choices))
    joined = ts.join(contract, choices)
    assert joined == ts.load(ROOT)[0] and (contract, choices) == before
    assert provider_choices.split(joined) == (contract, choices)


def test_a_contract_that_holds_the_choices_is_read_as_it_is() -> None:
    joined, _ = ts.load(ROOT)
    assert ts.holds_choices(joined) and not ts.holds_choices(_parts()[0])
    assert ts.join(joined, {"model": {"primary": {"provider": "Other"}}}) is joined


def test_the_work_tree_may_not_hold_them_in_the_contract(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    path = root / ts._INFERENCE_PROVIDER
    path.write_text(yaml.safe_dump(ts.load(root)[0]), encoding="utf-8")
    with pytest.raises(ts.TierSelectionError, match="they are project settings, ports.run_persona.litellm"):
        ts.load(root)


@pytest.mark.parametrize(
    ("edit", "words"),
    [
        (lambda c: c.update(model=["x"]), "ports.run_persona.litellm.model: must be a mapping"),
        (lambda c: c["model"].update(spare={"provider": "x"}), r"model names \['spare'\], not a tier role"),
        (lambda c: c["model"]["primary"].update(note="x"), r"model.primary names \['note'\]; its fields are billing_shape,"),
        (lambda c: c["model"]["primary"].update(model=3), "model.primary takes text for"),
        (lambda c: c["model"]["warm_fetched_escape_hatch"].pop("billing_shape"), "escape_hatch.billing_shape None is not in"),
        (lambda c: c["model"]["primary"].update(billing_shape="free"), "primary.billing_shape 'free' is not in"),
        (lambda c: c["model"].update(primary="x"), "model.primary takes text for"),
        (lambda c: c.pop("model"), "ports.run_persona.litellm.model: no value; set it in ontheloop/project.yaml"),
        (lambda c: c.update(personas=["x"]), "ports.run_persona.litellm.personas: must be a mapping"),
        (lambda c: c["personas"].update(plan_critic="aggregator"), r"personas gives \['plan_critic'\] a first role outside"),
    ],
)
def test_a_choice_that_does_not_fit_is_refused_by_name(
    tmp_path: Path, edit: Callable[[dict[str, Any]], Any], words: str
) -> None:
    root = cap.contracts_copy(tmp_path)
    _, choices = _parts()
    edit(choices)
    provider_choices.set_choices(root, choices)
    with pytest.raises(ts.TierSelectionError, match=words):
        ts.load(root)
    with pytest.raises(keyed_run.Refusal, match="provider"):
        keyed_run.role_provider(root, "primary")


def test_an_unknown_key_in_a_choice_is_named() -> None:
    contract, choices = _parts()
    choices["model"]["primary"].update(note="why this model", model=3)
    with pytest.raises(ts.TierSelectionError, match=r"names \['note'\]; its fields are billing_shape, model, provider") as got:
        ts.join(contract, choices)
    assert "text" not in str(got.value)


@pytest.mark.parametrize(
    ("role", "edit", "words"),
    [
        ("primary", lambda m: m.pop("primary"), r"tier_models_row\].*set ports.run_persona.litellm.model.primary"),
        ("primary", lambda m: m["primary"].pop("model"), r"tier_models_row\].*set ports.run_persona.litellm.model.primary"),
        ("primary", lambda m: m["primary"].update(billing_shape="fixed_non_rollover_allowance"), "primary_billing_shape"),
        ("warm_fetched_escape_hatch", lambda m: m["warm_fetched_escape_hatch"].update(billing_shape="local"), "local_billing"),
    ],
)
def test_a_role_left_open_or_misbilled_is_refused(
    tmp_path: Path, role: str, edit: Callable[[dict[str, Any]], Any], words: str
) -> None:
    root = cap.contracts_copy(tmp_path)
    _, choices = _parts()
    edit(choices["model"])
    provider_choices.set_choices(root, choices)
    provider, config = ts.load(root)
    with pytest.raises(ts.TierSelectionError, match=words):
        ts.resolve("plan_critic", role, inference_provider=provider, project_configuration=config)


def test_a_billing_shape_with_no_assertion_is_refused(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    path = root / ts._INFERENCE_PROVIDER
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    contract["tier_model"]["billing_shape_vocabulary"].append("prepaid")
    path.write_text(yaml.safe_dump(contract), encoding="utf-8")
    _, choices = _parts()
    choices["model"]["warm_fetched_escape_hatch"]["billing_shape"] = "prepaid"
    provider_choices.set_choices(root, choices)
    provider, config = ts.load(root)
    with pytest.raises(ts.TierSelectionError, match="'prepaid' has no cold-start assertion"):
        ts.resolve("plan_critic", "warm_fetched_escape_hatch", inference_provider=provider, project_configuration=config)


def _assert_the_rule(tiers: list[dict[str, Any]]) -> None:
    """Decision 173 clause 4, written out here so that the resolver's own table is not what it is compared with."""
    by_shape = {"metered_marginal": "credential_liveness", "fixed_non_rollover_allowance": "remaining_allowance"}
    for tier in tiers:
        deferred = tier["state"].startswith("Deferred")
        assert tier["cold_start_assertion"] == ("not_applicable" if deferred else by_shape[tier["billing_shape"]]), tier
    got = {tier["role"]: tier["cold_start_assertion"] for tier in tiers}
    today = {
        "primary": "credential_liveness",
        "warm_fetched_escape_hatch": "remaining_allowance",
        "aggregator": "not_applicable",
    }
    assert got.items() >= today.items()


def test_every_tier_gets_the_assertion_its_billing_shape_and_state_give() -> None:
    contract, choices = _parts()
    _assert_the_rule(ts.join(contract, choices)["tier_model"]["tiers"])
    contract["tier_model"]["tiers"].append({"role": "spare", "selection_ref": "x.tier_4", "state": "Committed"})
    choices["model"]["spare"] = {"provider": "x", "model": "x/y", "billing_shape": "fixed_non_rollover_allowance"}
    tiers = ts.join(contract, choices)["tier_model"]["tiers"]
    _assert_the_rule(tiers)
    tiers[-1]["cold_start_assertion"] = "credential_liveness"
    with pytest.raises(AssertionError):
        _assert_the_rule(tiers)
    with pytest.raises(AssertionError):
        _assert_the_rule(tiers[1:-1])


def test_a_project_that_names_no_persona_serves_none(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    provider_choices.set_choices(root, {"model": _parts()[1]["model"]})
    provider, config = ts.load(root)
    assert ts.resolve_all(inference_provider=provider, project_configuration=config) == []


def test_a_clone_file_may_not_set_a_choice(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    clone = resolve(root, release_root=root).runtime_root / "config.yaml"
    clone.parent.mkdir(parents=True)
    other = {"primary": {"provider": "Other-direct", "model": "other/x", "billing_shape": "metered_marginal"}}
    body = {"schema_version": 1, "ports": {"run_persona": {"litellm": {"model": other, "personas": {}}}}}
    clone.write_text(yaml.safe_dump(body), encoding="utf-8")
    with pytest.raises(ts.TierSelectionError, match=r"litellm.model: its layers \(project_file\) exclude clone_file"):
        ts.load(root)


def _commit(root: Path, message: str) -> str:
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", message, "--no-verify"], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
