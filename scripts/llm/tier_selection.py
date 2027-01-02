"""Resolve each verdict persona and tier role to one model selection (T4.32 c1, plan 1 of 2).

load reads docs/contracts/inference-provider.yaml with the project's choices joined in: which provider and model fill
each role, and the personas the lane serves with each one's first role, the project settings under CHOICES (rec-7810).
resolve and resolve_all are pure over that document, docs/contracts/project-configuration.yaml and the capability class
settings load_capability reads through scripts.settings (rec-6306). No AWS, no network, no model call.
Refusals follow Decision 173 clause 2(a), 2(b), 2(d) and clause 4, and Decision 206 clause 3.

An end_user resolution reads this repository's own tier rows only until the project settings file
(project-configuration.yaml files.project_file) exists (T4.24 c16, SA-13 in docs/contracts/ports.yaml).

CLI: python -m scripts.llm.tier_selection --check [--root PATH]
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

import yaml

from ontheloop.paths import ProjectRootNotFound, contract_rel, contract_schema, release_root
from scripts.settings import Settings, SettingsError
from scripts.settings import load as load_settings
from scripts.settings.schema import load_schema

_INFERENCE_PROVIDER = contract_rel("inference-provider.yaml")
_PROJECT_CONFIGURATION = contract_rel("project-configuration.yaml")
_ROLES = ("primary", "warm_fetched_escape_hatch")
_MEMBERS_ROW = "project.capability_class.members"
_CLASSES_ROW = "project.capability_class.classes"
_ENV_ROW_PREFIX = "ports.run_persona.litellm.api_key."  # pragma: allowlist secret
CHOICES = "ports.run_persona.litellm"  # .model and .personas in the project settings file
_CHOICE_NAMES = ("model", "personas")
_CHOICE_KEYS = {"provider", "model", "billing_shape"}
_ASSERTIONS = {"fixed_non_rollover_allowance": "remaining_allowance", "metered_marginal": "credential_liveness"}
_LOG = logging.getLogger("ontheloop.tier_selection")


class TierSelectionError(ValueError):
    """A selection the contracts do not permit; the message names the persona, role and rule."""


@dataclass(frozen=True)
class Selection:
    persona: str
    role: str
    provider: str
    model: str
    thinking: str
    effort: str
    billing_shape: str
    cold_start_assertion: str
    env_name: str


@dataclass(frozen=True)
class Capability:
    """The two project.capability_class settings, and where the settings loader found each one."""

    members: Any
    classes: Any
    origins: tuple[str, ...] = field(default=(), compare=False)


def _refuse(persona: str, role: str, rule: str, detail: str) -> TierSelectionError:
    return TierSelectionError(f"tier selection refused for {persona} {role} [{rule}]: {detail}")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def is_deferred(tier: dict[str, Any]) -> bool:
    """Whether a tier role is not committed yet."""
    return str(tier.get("state", "")).startswith("Deferred")


def holds_choices(contract: dict[str, Any]) -> bool:
    """Whether the contract names the choices itself, as it did until they became project settings."""
    formats = _mapping(contract.get("model_id_formats"))
    selection = _mapping(formats.get("litellm_persona_selection"))
    return "litellm_tier_models" in formats or "personas" in selection or "first_role" in selection


def choices_in(project: dict[str, Any]) -> dict[str, Any]:
    """The choices of a parsed project settings file, for a caller that reads one at an old commit."""
    node: Any = project
    for part in CHOICES.split("."):
        node = _mapping(node).get(part)
    return {name: node[name] for name in _CHOICE_NAMES if name in _mapping(node)}


def join(contract: dict[str, Any], choices: dict[str, Any]) -> dict[str, Any]:
    """The contract with the choices in it, the one shape resolve reads. A contract that holds them already is returned."""
    if holds_choices(contract):
        return contract
    models = choices.get("model", {})
    tiers = _mapping(contract.get("tier_model")).get("tiers")
    roles = {t["role"]: t for t in tiers or [] if isinstance(t, dict) and "role" in t}
    if not isinstance(models, dict) or (unknown := sorted(map(str, set(models) - set(roles)))):
        found = "is not a mapping" if not isinstance(models, dict) else f"names {unknown}, not a tier role"
        raise TierSelectionError(f"tier selection refused: {CHOICES}.model {found}")
    personas = choices.get("personas", {})
    if not isinstance(personas, dict) or (stray := [p for p, role in personas.items() if role not in _ROLES]):
        found = "is not a mapping" if not isinstance(personas, dict) else f"gives {stray} a first role outside {_ROLES}"
        raise TierSelectionError(f"tier selection refused: {CHOICES}.personas {found}")
    shapes = _mapping(contract.get("tier_model")).get("billing_shape_vocabulary") or []
    rows: dict[str, Any] = {}
    filled = []
    for role, tier in roles.items():
        choice = models.get(role)
        if choice is None:
            filled.append(tier)
            continue
        fields = ", ".join(sorted(_CHOICE_KEYS))
        if stray := sorted(map(str, set(_mapping(choice)) - _CHOICE_KEYS)):
            raise TierSelectionError(f"tier selection refused: {CHOICES}.model.{role} names {stray}; its fields are {fields}")
        if not isinstance(choice, dict) or not all(isinstance(v, str) for v in choice.values()):
            raise TierSelectionError(f"tier selection refused: {CHOICES}.model.{role} takes text for {fields}")
        shape = choice.get("billing_shape")
        if shape not in shapes:
            raise TierSelectionError(
                f"tier selection refused: {CHOICES}.model.{role}.billing_shape {shape!r} is not in {shapes}"
            )
        assertion = "not_applicable" if is_deferred(tier) else _ASSERTIONS.get(str(shape))
        filled.append({**tier, "billing_shape": shape, "cold_start_assertion": assertion})
        named = {"default_model": choice["model"]} if "model" in choice else {}
        row = {"provider": choice.get("provider"), "models": list(named.values()), **named}
        rows[str(tier.get("selection_ref")).rsplit(".", 1)[-1]] = row
    formats = _mapping(contract.get("model_id_formats"))
    selection = {
        **_mapping(formats.get("litellm_persona_selection")),
        "personas": list(personas),
        "first_role": {persona: role for persona, role in personas.items() if role != _ROLES[0]},
    }
    return {
        **contract,
        "tier_model": {**_mapping(contract.get("tier_model")), "tiers": filled},
        "model_id_formats": {**formats, "litellm_tier_models": rows, "litellm_persona_selection": selection},
    }


def _tier_row(role: str, inference_provider: dict[str, Any]) -> dict[str, Any] | None:
    tiers = _mapping(inference_provider.get("tier_model")).get("tiers")
    for row in tiers if isinstance(tiers, list) else []:
        if isinstance(row, dict) and row.get("role") == role:
            return row
    return None


def _models_row(tier: dict[str, Any], inference_provider: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    ref = tier.get("selection_ref")
    name = ref.rsplit(".", 1)[-1] if isinstance(ref, str) else ""
    rows = _mapping(_mapping(inference_provider.get("model_id_formats")).get("litellm_tier_models"))
    row = rows.get(name)
    return name, row if isinstance(row, dict) else {}


def _prefix(persona: str, role: str, inference_provider: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
    tier = _tier_row(role, inference_provider)
    if tier is None or is_deferred(tier):
        raise _refuse(persona, role, "tier_not_committed", "no committed tier_model.tiers row carries this role")
    name, row = _models_row(tier, inference_provider)
    models = row.get("models")
    default = row.get("default_model")
    if not row or not isinstance(models, list) or not isinstance(default, str) or default not in models:
        detail = f"litellm_tier_models.{name} lacks a default_model listed in models; set {CHOICES}.model.{role}"
        raise _refuse(persona, role, "tier_models_row", detail)
    prefixes = {m.split("/", 1)[0] for m in models if isinstance(m, str)}
    if len(prefixes) != 1:
        raise _refuse(
            persona, role, "tier_models_row", f"litellm_tier_models.{name} models mix LiteLLM prefixes {sorted(prefixes)}"
        )
    return tier, row, default.split("/", 1)[0]


def persona_names(inference_provider: dict[str, Any]) -> list[str]:
    """The personas a joined document serves."""
    block = _mapping(_mapping(inference_provider.get("model_id_formats")).get("litellm_persona_selection"))
    names = block.get("personas")
    return list(names) if isinstance(names, list) else []


def first_role(persona: str, inference_provider: dict[str, Any]) -> str:
    """The role a persona's first route uses: litellm_persona_selection.first_role, else primary."""
    if persona not in persona_names(inference_provider):
        raise _refuse(persona, "first", "unknown_persona", f"known personas are {persona_names(inference_provider)}")
    block = _mapping(_mapping(inference_provider.get("model_id_formats")).get("litellm_persona_selection"))
    named = block.get("first_role", {})
    if not isinstance(named, dict):
        raise _refuse(persona, "first", "malformed_map", "litellm_persona_selection.first_role must be a mapping")
    if stray := sorted(str(key) for key in named if key not in persona_names(inference_provider)):
        raise _refuse(persona, "first", "unknown_persona_key", f"first_role names {stray}, no persona the lane serves")
    role = named.get(persona, _ROLES[0])
    if role not in _ROLES:
        raise _refuse(persona, "first", "unknown_role", f"first_role {role!r} is not one of {list(_ROLES)}")
    return str(role)


def _default_local(project_configuration: dict[str, Any], row_id: str) -> Any:
    rows = project_configuration.get("settings")
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("id") == row_id:
            return _mapping(row.get("defaults")).get("local")
    return None


def built_in_capability(project_configuration: dict[str, Any]) -> Capability:
    """The rows' built-in defaults, for a caller that holds only the two contracts (a read at an old commit)."""
    return Capability(_default_local(project_configuration, _MEMBERS_ROW), _default_local(project_configuration, _CLASSES_ROW))


def _class_settings(persona: str, role: str, capability: Capability) -> dict[str, Any]:
    members, classes = capability.members, capability.classes
    if not isinstance(members, dict) or not isinstance(classes, dict):
        raise _refuse(persona, role, "capability_class", f"rows {_MEMBERS_ROW} and {_CLASSES_ROW} must be mappings")
    name = members.get(persona)
    if not isinstance(name, str):
        raise _refuse(persona, role, "capability_class", f"{_MEMBERS_ROW} has no string class for {persona}")
    entry = classes.get(name)
    if not isinstance(entry, dict):
        raise _refuse(persona, role, "capability_class", f"{_CLASSES_ROW} has no entry for class {name!r}")
    settings = entry.get(role)
    if not isinstance(settings, dict):
        raise _refuse(persona, role, "capability_class", f"class {name!r} has no settings mapping for this role")
    return settings


def _row_defaults(project_configuration: dict[str, Any], row_id: str, found: list[str]) -> dict[str, Any] | None:
    settings = project_configuration.get("settings")
    rows = settings if isinstance(settings, list) else []
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == row_id), None)
    if row is None:
        found.append(f"row {row_id} is missing")
        return None
    defaults = _mapping(row.get("defaults"))
    if not isinstance(defaults.get("local"), dict):
        found.append(f"row {row_id} defaults.local is not a mapping")
    if defaults.get("local") != defaults.get("cloud"):
        found.append(f"row {row_id} defaults.local differs from defaults.cloud")
    return defaults


def _role_findings(name: str, role: str, setting: Any, vocabulary: dict[str, Any]) -> list[str]:
    if not isinstance(setting, dict):
        return [f"class {name!r} role {role} is not a mapping"]
    found = [
        f"class {name!r} role {role} holds key {k!r}, not thinking or effort"
        for k in sorted(set(setting) - {"thinking", "effort"})
    ]
    for key in ("thinking", "effort"):
        allowed = vocabulary.get(key)
        if setting.get(key) not in (allowed if isinstance(allowed, list) else []):
            found.append(f"class {name!r} role {role} {key} {setting.get(key)!r} is outside the vocabulary")
    return found


def _class_findings(name: str, entry: Any, values: list[Any], models: list[Any], vocabulary: dict[str, Any]) -> list[str]:
    found = [f"classes row key {name!r} is outside capability_class.values"] if name not in values else []
    if not isinstance(entry, dict):
        return [*found, f"class {name!r} is not a mapping"]
    if entry.get("claude_code_model") not in models:
        found.append(
            f"class {name!r} claude_code_model {entry.get('claude_code_model')!r} is outside claude_code_model_values"
        )
    found += [
        f"class {name!r} has role key {k!r}, not primary or warm_fetched_escape_hatch"
        for k in entry
        if k != "claude_code_model" and k not in _ROLES
    ]
    for role in _ROLES:
        found += _role_findings(name, role, entry.get(role), vocabulary)
    return found


def _member_findings(members: dict[str, Any], classes: dict[str, Any], persona_names: list[Any]) -> list[str]:
    found: list[str] = []
    for member, name in members.items():
        if not isinstance(name, str):
            found.append(f"member {member} has a non-string class {name!r}")
        elif name not in classes:
            found.append(f"member {member} names class {name!r}, which the classes row lacks")
    for persona in persona_names:
        if not isinstance(persona, str):
            found.append(f"personas element {persona!r} is not a string")
        elif persona not in members:
            found.append(f"persona {persona} has no member row")
    return found


def _rule_a_findings(members: dict[str, Any], values: list[Any]) -> list[str]:
    rank = {v: i for i, v in enumerate(values)}  # values run highest first
    critic, scout = members.get("plan_critic"), members.get("decision_scout")
    ranked = isinstance(critic, str) and isinstance(scout, str) and critic in rank and scout in rank
    if ranked and rank[critic] < rank[scout]:
        return []
    return [f"rule (a): plan_critic class {critic!r} does not rank strictly above decision_scout class {scout!r}"]


def capability_class_findings(
    inference_provider: dict[str, Any], project_configuration: dict[str, Any], registry_personas: list[str]
) -> list[str]:
    """One string per breach of the capability_class rows; never raises."""
    found: list[str] = []
    members_defaults = _row_defaults(project_configuration, _MEMBERS_ROW, found) or {}
    classes_defaults = _row_defaults(project_configuration, _CLASSES_ROW, found) or {}
    members = _mapping(members_defaults.get("local"))
    classes = _mapping(classes_defaults.get("local"))
    block = _mapping(inference_provider.get("capability_class"))
    raw_values, raw_models = block.get("values"), block.get("claude_code_model_values")
    values: list[Any] = raw_values if isinstance(raw_values, list) else []
    models: list[Any] = raw_models if isinstance(raw_models, list) else []
    selection = _mapping(_mapping(inference_provider.get("model_id_formats")).get("litellm_persona_selection"))
    vocabulary = _mapping(selection.get("vocabulary"))
    found += _member_findings(members, classes, [*registry_personas, *persona_names(inference_provider)])
    for name, entry in classes.items():
        found += _class_findings(name, entry, values, models, vocabulary)
    return found + _rule_a_findings(members, values)


def _assertion(persona: str, role: str, tier: dict[str, Any]) -> str:
    """The role's cold-start assertion, refused unless its billing shape gives it (Decision 173 clause 4)."""
    billing, assertion = tier.get("billing_shape"), tier.get("cold_start_assertion")
    if billing == "local":
        raise _refuse(persona, role, "local_billing_shape", "no tier role may carry billing_shape local")
    expected = _ASSERTIONS.get(str(billing))
    if expected is None:
        detail = f"billing_shape {billing!r} has no cold-start assertion; the shapes that have one are {sorted(_ASSERTIONS)}"
        raise _refuse(persona, role, "clause4 billing_shape", detail)
    if assertion != expected:
        raise _refuse(
            persona,
            role,
            "clause4 cold_start_assertion",
            f"billing_shape {billing!r} requires {expected!r}, found {assertion!r}",
        )
    return expected


def resolve(
    persona: str,
    role: str,
    *,
    inference_provider: dict[str, Any],
    project_configuration: dict[str, Any],
    capability: Capability | None = None,
    credential_holder: str = "on_the_loop",
) -> Selection:
    """capability is load_capability's result; None reads the rows' built-in defaults."""
    if role not in _ROLES:
        raise _refuse(persona, role, "unknown_role", f"known roles are {list(_ROLES)}")
    model_formats = _mapping(inference_provider.get("model_id_formats"))
    personas = persona_names(inference_provider)
    if any(not isinstance(n, str) for n in personas):
        raise _refuse(persona, role, "capability_class", "litellm_persona_selection.personas holds a non-string element")
    if persona not in personas:
        raise _refuse(persona, role, "unknown_persona", f"known personas are {personas}")
    holders = _mapping(_mapping(_mapping(inference_provider.get("vocabulary")).get("axes")).get("credential_holder")).get(
        "values"
    )
    if credential_holder not in (holders if isinstance(holders, list) else []):
        raise _refuse(persona, role, "credential_holder_vocabulary", f"{credential_holder!r} is not in the axis values")
    if credential_holder == "end_user" and role != "primary":
        raise _refuse(
            persona,
            role,
            "end_user_primary_only",
            "until the project settings file (project-configuration.yaml files.project_file) exists "
            "an end_user resolution reads this repository's own rows, "
            "so only the primary role resolves (T4.24 c16, SA-13)",
        )

    tier, row, prefix = _prefix(persona, role, inference_provider)
    default = row["default_model"]
    retired = {r.get("id") for r in inference_provider.get("retired_providers", []) if isinstance(r, dict)}
    if prefix in retired:
        raise _refuse(persona, role, "2(a) retired_provider", f"{prefix!r} is listed in retired_providers")
    provider = str(row.get("provider", ""))
    vendor = provider.lower().removesuffix("-direct")
    if vendor != prefix:
        raise _refuse(
            persona, role, "provider_prefix_mismatch", f"provider {provider!r} differs from LiteLLM prefix {prefix!r}"
        )
    if credential_holder == "on_the_loop":
        other = next(r for r in _ROLES if r != role)
        if _prefix(persona, other, inference_provider)[2] == prefix:
            raise _refuse(persona, role, "2(b) vendor_independence", f"both roles resolve to the {prefix!r} vendor")
    billing = tier.get("billing_shape")
    if role == "primary" and billing != "metered_marginal":
        raise _refuse(
            persona, role, "2(d) primary_billing_shape", f"primary billing_shape is {billing!r}, not metered_marginal"
        )
    assertion = _assertion(persona, role, tier)

    selection_block = _mapping(model_formats.get("litellm_persona_selection"))
    vocabulary = _mapping(selection_block.get("vocabulary"))
    settings = _class_settings(persona, role, capability or built_in_capability(project_configuration))
    for key in ("thinking", "effort"):
        allowed = vocabulary.get(key)
        if settings.get(key) not in (allowed if isinstance(allowed, list) else []):
            raise _refuse(
                persona, role, "persona_settings", f"{key} {settings.get(key)!r} is outside the vocabulary {allowed}"
            )

    row_id = _ENV_ROW_PREFIX + role
    matched_rows = [r for r in project_configuration.get("settings", []) if isinstance(r, dict) and r.get("id") == row_id]
    if not matched_rows:
        raise _refuse(persona, role, "api_key_row", f"project-configuration has no row {row_id}")
    declared = matched_rows[0].get("variable")
    if declared != f"{prefix.upper()}_API_KEY":
        raise _refuse(persona, role, "api_key_row", f"{row_id} variable {declared!r} is not {prefix.upper()}_API_KEY")

    return Selection(
        persona=persona,
        role=role,
        provider=provider,
        model=default,
        thinking=settings["thinking"],
        effort=settings["effort"],
        billing_shape=str(billing),
        cold_start_assertion=assertion,
        env_name=declared,
    )


def resolve_all(
    *,
    inference_provider: dict[str, Any],
    project_configuration: dict[str, Any],
    capability: Capability | None = None,
    credential_holder: str = "on_the_loop",
) -> list[Selection]:
    personas = persona_names(inference_provider)
    roles = _ROLES[:1] if credential_holder == "end_user" else _ROLES
    return [
        resolve(
            persona,
            role,
            inference_provider=inference_provider,
            project_configuration=project_configuration,
            capability=capability,
            credential_holder=credential_holder,
        )
        for persona in personas
        for role in roles
    ]


def load_one(path: Path | Traversable) -> dict[str, Any]:
    """One YAML file as a mapping, or a TierSelectionError that names it."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise TierSelectionError(f"cannot read or parse {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise TierSelectionError(f"{path} is not a YAML mapping")
    return data


def _settings(root: Path | None) -> Settings:
    """The settings of root, or of the checkout this release runs from, so no working folder picks a reviewer's model."""
    base = root if root is not None else release_root()
    return load_settings(base, schema=load_schema(base))


def load(root: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """The provider contract joined with the project's choices, and the settings registry.

    With a root, every file is read there. With none, the contracts are the shipped ones and the choices are those of
    the checkout that ships them.
    """
    rels = (_INFERENCE_PROVIDER, _PROJECT_CONFIGURATION)
    contract, registry = (load_one(contract_schema(Path(rel).name) if root is None else root / rel) for rel in rels)
    if holds_choices(contract):
        raise TierSelectionError(f"{_INFERENCE_PROVIDER} names providers or personas; they are project settings, {CHOICES}")
    try:
        settings = _settings(root)
        choices = {name: settings.get(f"{CHOICES}.{name}").value for name in _CHOICE_NAMES}
    except (SettingsError, ProjectRootNotFound) as exc:
        raise TierSelectionError(f"tier selection refused: {exc}") from exc
    return join(contract, choices), registry


def load_capability(root: Path | None = None) -> Capability:
    """Both settings through the loader, as load reads the choices; warns when a clone file sets either."""
    try:
        settings = _settings(root)
        found = {key: settings.get(key) for key in (_MEMBERS_ROW, _CLASSES_ROW)}
    except (SettingsError, ProjectRootNotFound) as exc:
        raise TierSelectionError(f"cannot read the capability class settings: {exc}") from exc
    for key, got in found.items():
        if got.layer == "clone_file":
            _LOG.warning("%s comes from this clone's %s: runs here can differ from the project's", key, got.source)
    origins = tuple(f"{key} from {got.layer} ({got.source})" for key, got in found.items())
    return Capability(found[_MEMBERS_ROW].value, found[_CLASSES_ROW].value, origins)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve verdict persona model selections")
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        provider, config = load(args.root)
        capability = load_capability(args.root)
        selections = resolve_all(inference_provider=provider, project_configuration=config, capability=capability)
    except TierSelectionError as exc:
        print(exc)
        return 1
    for s in selections:
        print(f"{s.persona} {s.role} {s.model} thinking={s.thinking} effort={s.effort} key={s.env_name}")
    for origin in capability.origins:
        print(origin)
    print("TIER-SELECTION OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
