"""CI-RCA taxonomy coverage check (Decision 60)."""

from __future__ import annotations

from scripts.checks import _common, registry
from scripts.checks.contracts import release_table
from scripts.paths import release_root, role, role_rel

_SHIPPING_BUCKETS = ("core_engine", "optional_profile")


def _part_names() -> tuple[str, str]:
    return role("ci_rca_taxonomy").relative_to(release_root()).as_posix(), role_rel("ci_rca_taxonomy_instance")


def _belongs_in_shipped(name: str, table: release_table.Table) -> bool:
    module = registry.resolve(name).__module__
    rel = module.replace(".", "/") + ".py"
    if not (_common.ROOT / rel).exists():
        rel = module.replace(".", "/") + "/__init__.py"
    row = table.resolve(rel)
    return row is not None and row.kind == "bucket" and row.bucket in _SHIPPING_BUCKETS


def _partition_findings() -> tuple[list[str], int]:
    """Each function_to_category row sits in the part its check module's release row names. Never raises."""
    from scripts.ci_rca.taxonomy import load_parts  # noqa: PLC0415

    shipped_name, instance_name = _part_names()
    try:
        shipped, instance = load_parts()
    except (OSError, ValueError) as exc:
        return [f"CI-RCA taxonomy partition: a taxonomy part is unreadable: {exc}"], 0
    try:
        table = release_table.load()
    except (OSError, ValueError) as exc:
        return [f"CI-RCA taxonomy partition: release-classification.yaml is unreadable: {exc}"], 0
    rows = [(n, "shipped") for n in (shipped.get("function_to_category") or {})]
    rows += [(n, "instance") for n in (instance.get("function_to_category") or {})]
    findings: list[str] = []
    for name, where in rows:
        try:
            want = "shipped" if _belongs_in_shipped(name, table) else "instance"
        except registry.UnknownCheckError:
            findings.append(f"CI-RCA taxonomy partition: row {name!r} has no registered check")
            continue
        except Exception as exc:  # noqa: BLE001 - a check module that fails to import is a finding, not a raise
            findings.append(f"CI-RCA taxonomy partition: check {name!r} cannot be resolved: {type(exc).__name__}: {exc}")
            continue
        if want != where:
            home = shipped_name if want == "shipped" else instance_name
            findings.append(f"CI-RCA taxonomy partition: row {name!r} belongs in {home} (its module's release row)")
    return findings, len(rows)


@registry.register("validate_ci_rca_taxonomy", owner="platform")
def validate_ci_rca_taxonomy(failed: list[str]) -> None:
    """Fail if any .github/workflows/*.yml workflow name is absent from the workflows map.

    Pure file-glob + YAML parse (sub-100ms); --pre eligible (Decision 60).
    Declares examined(workflow names + registered checks + declared failure_categories,
    unit="taxonomy_subjects") on the success exit (Decision 170).
    """
    print("\n=== CI-RCA taxonomy coverage (workflows map) ===")
    from scripts.ci_rca.taxonomy import enumerate_workflow_names, load_taxonomy  # noqa: PLC0415

    try:
        taxonomy = load_taxonomy()
    except (FileNotFoundError, ValueError) as exc:
        failed.append(f"CI-RCA taxonomy coverage: {exc}")
        return

    workflows_map: dict[str, dict] = taxonomy.get("workflows") or {}
    shipped_name, instance_name = _part_names()
    actual_names = enumerate_workflow_names()
    missing = [n for n in actual_names if n not in workflows_map]
    if missing:
        for n in missing:
            failed.append(f"CI-RCA taxonomy: workflow {n!r} absent from workflows in {instance_name}")
        return
    print(f"All {len(actual_names)} workflow name(s) present in workflows.")

    # Check 1b: every REGISTERED check resolves to a category in function_to_category -- a
    # PRECONDITION of the Priority-0 attribution path (scripts.ci_rca.taxonomy.classify_failure/
    # classify_failures resolve an attributed check's failure_category through
    # func_map[check_name]), not standalone hygiene. Same shape as the workflows coverage
    # assertion above.
    func_map: dict[str, str] = taxonomy.get("function_to_category") or {}
    registered_checks = sorted(registry.all_checks())
    unmapped_checks = [c for c in registered_checks if c not in func_map]
    if unmapped_checks:
        for c in unmapped_checks:
            failed.append(
                f"CI-RCA taxonomy: registered check {c!r} absent from function_to_category in "
                f"{shipped_name} and {instance_name} (Priority-0 attribution precondition)"
            )
        return
    print(f"All {len(registered_checks)} registered check(s) present in function_to_category.")

    # Check 2: failure_categories list matches classifier's actual category set
    failure_categories = taxonomy.get("failure_categories")
    if failure_categories is None:
        failed.append("CI-RCA taxonomy: missing top-level 'failure_categories:' list in {shipped_name}")
        return
    declared = set(failure_categories)

    # Collect categories used in function_to_category and step_name_to_category
    func_map = taxonomy.get("function_to_category") or {}
    step_map = taxonomy.get("step_name_to_category") or {}
    used_cats = set(func_map.values()) | set(step_map.values())
    # Also include code-emitted sentinels which classify_failure can return without a map entry:
    # "unknown" (taxonomy_fallback) and "evidence_insufficient" (the refusal verdict, emitted at
    # the classify_failure/classify_failures call sites, never via a func_map/step_map entry).
    used_cats.add("unknown")
    used_cats.add("evidence_insufficient")

    # Add categories from log_pattern_to_category
    for entry in taxonomy.get("log_pattern_to_category") or []:
        cat = entry.get("category")
        if cat:
            used_cats.add(cat)

    missing_from_yaml = used_cats - declared
    if missing_from_yaml:
        for cat in sorted(missing_from_yaml):
            failed.append(
                f"CI-RCA taxonomy: category {cat!r} used in taxonomy maps but absent from "
                f"failure_categories list in {shipped_name}"
            )
        return

    # Check reverse: every declared category must appear in a classifier map or in agent_only_categories
    agent_only = set(taxonomy.get("agent_only_categories") or [])
    unclassifiable = declared - used_cats - agent_only
    if unclassifiable:
        for cat in sorted(unclassifiable):
            failed.append(
                f"CI-RCA taxonomy: category {cat!r} declared in failure_categories but absent from "
                f"all classifier maps and agent_only_categories in {shipped_name} "
                f"(Decision 60: no dead enum branches)"
            )
        return
    print(f"failure_categories list has {len(declared)} entries; all used categories declared.")
    partition_failures, partition_rows = _partition_findings()
    if partition_failures:
        failed.extend(partition_failures)
        return
    print(f"{partition_rows} function_to_category row(s) sit in the part their module's release row names.")
    registry.examined(len(actual_names) + len(registered_checks) + len(declared) + partition_rows, unit="taxonomy_subjects")
