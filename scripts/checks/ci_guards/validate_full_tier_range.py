"""Class D evaluator for docs/contracts/full-tier-range.yaml (Decision 168).

Derive-and-assert: the variables, full-tier sibling slugs and full-tier job and step names the contract declares must
equal the live constants in scripts.checks._common, scripts.ci_rca.vacuous_pass, scripts.ci_rca.fingerprint and
scripts.ci.last_green, and each sibling slug must be the slug of a CI-tier workflow in config/ci_rca_taxonomy.yaml.
"""

from __future__ import annotations

import yaml

from scripts.checks import _common, registry
from scripts.ci import batch_range, last_green, trailer_range
from scripts.ci_rca import fingerprint, vacuous_pass
from scripts.ci_rca.evidence._bundle_core import _slugify_workflow

_CONTRACT_BASENAME = "full-tier-range.yaml"
_TAXONOMY_RELPATH = ("config", "ci_rca_taxonomy.yaml")
_CHECK_LABEL = "Full-tier range contract"
_CI_TIER = "CI"
_REGISTRY_RELPATH = ("config", "agent", "data_quality", "source_registry.yaml")


def _load(path_parts: tuple[str, ...]) -> dict:
    data = yaml.safe_load(_common.ROOT.joinpath(*path_parts).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path_parts[-1]}: top-level is not a mapping")
    return data


def _str_list(value: object) -> list[str] | None:
    return list(value) if isinstance(value, list) and all(isinstance(v, str) for v in value) else None


def _vehicle_errors(contract: dict) -> tuple[list[str], int]:
    vehicle = contract.get("vehicle")
    if not isinstance(vehicle, dict):
        return ["vehicle key missing or not a mapping"], 0
    record, alarms = vehicle.get("record"), vehicle.get("alarms")
    if not isinstance(record, dict) or not isinstance(alarms, dict):
        return ["vehicle.record or vehicle.alarms missing or not a mapping"], 0
    errors: list[str] = []
    for label, declared, live in (
        ("vehicle.group", vehicle.get("group"), batch_range.GROUP),
        ("vehicle.record.artifact", record.get("artifact"), batch_range.RECORD_ARTIFACT),
        ("vehicle.record.env", record.get("env"), batch_range.RECORD_ENV),
        ("vehicle.alarms.source", alarms.get("source"), batch_range.ALARM_SOURCE),
    ):
        if declared != live:
            errors.append(f"{label} drift: contract declares {declared!r}, live is {live!r}")
    fields, classes = _str_list(record.get("fields")), _str_list(alarms.get("classes"))
    if fields != list(batch_range.RECORD_FIELDS):
        errors.append(
            f"vehicle.record.fields drift: contract declares {fields!r}, live is {list(batch_range.RECORD_FIELDS)!r}"
        )
    if classes is None or sorted(classes) != sorted(batch_range.ALARM_CLASSES):
        errors.append(
            f"vehicle.alarms.classes drift: contract declares {classes!r}, live is {list(batch_range.ALARM_CLASSES)!r}"
        )
    hours = alarms.get("stale_after_hours")
    if isinstance(hours, bool) or not isinstance(hours, (int, float)):
        errors.append(f"vehicle.alarms.stale_after_hours must be a number, got {hours!r}")
    elif hours * 3600 != batch_range.STALE_AFTER_S:
        errors.append(f"vehicle.alarms.stale_after_hours drift: {hours!r} hours is not {batch_range.STALE_AFTER_S} s")
    try:
        rows = _load(_REGISTRY_RELPATH).get("entries")
        ids = {r.get("canonical_id") for r in rows or [] if isinstance(r, dict)}
    except (OSError, ValueError, yaml.YAMLError) as exc:
        errors.append(f"could not read source_registry.yaml: {type(exc).__name__}: {exc}")
        return errors, 7
    source = alarms.get("source")
    if batch_range.ALARM_SOURCE not in ids or not isinstance(source, str) or source not in ids:
        errors.append(f"vehicle.alarms.source {alarms.get('source')!r} is not a canonical_id in source_registry.yaml")
    return errors, 7


@registry.register("validate_full_tier_range", owner="platform")
def validate_full_tier_range(failed: list[str]) -> None:
    """Assert the contract's declared names agree with the live code and the taxonomy."""
    print(f"\n=== Full-tier range contract ({_CONTRACT_BASENAME}) ===")
    try:
        contract = _load(("docs", "contracts", _CONTRACT_BASENAME))
        taxonomy = _load(_TAXONOMY_RELPATH)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"FAIL: could not load inputs: {type(exc).__name__}: {exc}")
        failed.append(_CHECK_LABEL)
        return

    errors: list[str] = []
    variables = contract.get("variables")
    declared_vars = sorted(variables) if isinstance(variables, dict) else []
    live_vars = sorted([_common.FULL_TIER_PREV_ENV, _common.FULL_TIER_LAST_GREEN_ENV, vacuous_pass.RANGE_PREV_ENV])
    if declared_vars != live_vars:
        errors.append(f"variables drift: contract declares {declared_vars!r}, live is {live_vars!r}")

    ci_rca = contract.get("ci_rca")
    siblings = ci_rca.get("full_tier_siblings") if isinstance(ci_rca, dict) else None
    declared_slugs = siblings.get("slugs") if isinstance(siblings, dict) else None
    live_slugs = list(fingerprint.FULL_TIER_SIBLING_SLUGS)
    if declared_slugs != live_slugs:
        errors.append(f"sibling slugs drift: contract declares {declared_slugs!r}, fingerprint.py has {live_slugs!r}")

    workflows = taxonomy.get("workflows")
    ci_slugs = {
        _slugify_workflow(str(n))
        for n, row in (workflows or {}).items()
        if isinstance(row, dict) and row.get("tier") == _CI_TIER
    }
    for slug in live_slugs:
        if slug not in ci_slugs:
            errors.append(f"sibling slug {slug!r} is not the slug of a {_CI_TIER}-tier workflow in the taxonomy")

    terms = contract.get("terms")
    full_tier = terms.get("full_tier") if isinstance(terms, dict) else None
    full_tier = full_tier if isinstance(full_tier, dict) else {}
    if full_tier.get("job") != last_green.FULL_TIER_JOB:
        errors.append(f"job drift: contract declares {full_tier.get('job')!r}, live is {last_green.FULL_TIER_JOB!r}")
    if full_tier.get("step") != last_green.FULL_TIER_STEP:
        errors.append(f"step drift: contract declares {full_tier.get('step')!r}, live is {last_green.FULL_TIER_STEP!r}")

    census = contract.get("trailer_census")
    markers = census.get("markers") if isinstance(census, dict) else None
    markers = markers if isinstance(markers, dict) else {}
    for key, live in (("deferred", trailer_range.DEFERRED_MARKER), ("unreadable", trailer_range.UNREADABLE_MARKER)):
        if markers.get(key) != live:
            errors.append(f"trailer_census marker drift: contract declares {key}={markers.get(key)!r}, live is {live!r}")

    vehicle_errors, vehicle_examined = _vehicle_errors(contract)
    errors += vehicle_errors

    if errors:
        print("Contract/code drift:")
        for e in errors:
            print(f"  - {e}")
        failed.append(_CHECK_LABEL)
        return

    print("Contract matches live code (variables, sibling slugs, job and step names).")
    registry.examined(len(live_vars) + len(live_slugs) + 4 + vehicle_examined, unit="contract_fields")
