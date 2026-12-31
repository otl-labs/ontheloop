"""Lay the joined provider document out as its two files, so a test edits it as one (rec-7810)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from scripts.llm import tier_selection
from scripts.paths import resolve

# What tier_selection.load reads: the contract, the settings registry and the project settings file.
FILES = ("docs/contracts/inference-provider.yaml", "docs/contracts/project-configuration.yaml", "ontheloop/project.yaml")


def split(joined: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The contract without the choices, and the choices; tier_selection.join is the reverse."""
    contract = copy.deepcopy(joined)
    formats = contract["model_id_formats"]
    rows = formats.pop("litellm_tier_models")
    models: dict[str, Any] = {}
    for tier in contract["tier_model"]["tiers"]:
        tier.pop("cold_start_assertion", None)
        row = rows.get(tier["selection_ref"].rsplit(".", 1)[-1])
        shape = tier.pop("billing_shape", None)
        if row is None:
            continue
        choice = {"provider": row.get("provider"), "model": row.get("default_model"), "billing_shape": shape}
        models[tier["role"]] = {key: value for key, value in choice.items() if value is not None}
    selection = formats["litellm_persona_selection"]
    first = selection.pop("first_role")
    return contract, {"model": models, "personas": {p: first.get(p, "primary") for p in selection.pop("personas")}}


def set_choices(root: Path, choices: dict[str, Any]) -> Path:
    path = resolve(root, release_root=root).project_file
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    body["ports"]["run_persona"]["litellm"] = choices
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    return path


def write(root: Path, joined: dict[str, Any]) -> None:
    contract, choices = split(joined)
    text = yaml.safe_dump(contract, sort_keys=False)
    (root / tier_selection._INFERENCE_PROVIDER).write_text(text, encoding="utf-8")
    set_choices(root, choices)
