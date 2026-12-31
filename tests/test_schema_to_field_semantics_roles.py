"""Role-served paths of scripts/schema_to_field_semantics.py and the manifest copies held equal to the roles (rec-6215).

Separate module because tests/test_schema_to_field_semantics.py sits at its SLOC cap (Decision 128). The holding test
reads the package's paths/roles.yaml (Decision 301 cl.4): a repointed role row selects it, and it fails closed when a
manifest pre_globs copy of a schema file is left behind.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import yaml

import scripts.checks.contracts._manifest as contracts_manifest
import scripts.checks.ops_governance._manifest as ops_governance_manifest
from scripts import contract_rules
from scripts.checks import registry
from scripts.checks._schema import Entry
from scripts.checks.ops_governance import validate_field_semantics_drift as drift
from scripts.paths import PathRoleError, ProjectRootNotFound, role_rel

_ROOT = Path(__file__).parent.parent
_MODULE_PATH = _ROOT / "scripts" / "schema_to_field_semantics.py"
_ROLE_BY_BASENAME = {"field_semantics.yaml": "field_semantics", "field_semantics.static.yaml": "field_semantics_static"}
_MANIFESTS = (contracts_manifest, ops_governance_manifest)


def _load(name: str = "schema_to_field_semantics_roles_probe"):
    spec = importlib.util.spec_from_file_location(name, _MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def test_paths_follow_the_roles(tmp_path: Path) -> None:
    mod = _load()
    sidecar = tmp_path / "sidecar.yaml"
    output = tmp_path / "out.yaml"
    names = {"field_semantics_static": sidecar, "field_semantics": output}
    rels = {"field_semantics_static": "elsewhere/sidecar.yaml", "field_semantics": "elsewhere/out.yaml"}
    real_sidecar = mod._sidecar_path()
    sidecar.write_text(real_sidecar.read_text(encoding="utf-8"), encoding="utf-8")
    with (
        mock.patch.object(mod, "role", side_effect=lambda n: names[n]),
        mock.patch.object(mod, "role_rel", side_effect=lambda n: rels[n]),
    ):
        assert mod._SIDECAR_PATH == sidecar
        assert mod._OUTPUT_PATH == output
        assert "elsewhere/sidecar.yaml" in mod._generated_header()
        assert mod.generate()["ops_tables"]
    with pytest.raises(AttributeError):
        mod.no_such_name  # noqa: B018


def test_the_projection_reads_the_parts_the_contract_names(tmp_path: Path) -> None:
    mod = _load()
    made_up = {name: tmp_path / f"{name}.yaml" for name in ("first_part", "second_part", "third_part")}
    for name, part in made_up.items():
        entry = {
            "canonical_id": name,
            "acceptance_probes": [f"bin/x -m {name} --assert-clear"],
            "monitor_closes": ["--assert-clear"],
        }
        part.write_text(yaml.safe_dump({"entries": [entry]}), encoding="utf-8")
    table = {**contract_rules.role_table(), **{n: SimpleNamespace(root="release", path=str(p)) for n, p in made_up.items()}}
    lineage = {"allowed_values": {"registry_roles": list(made_up), "key": "canonical_id"}}
    with (
        mock.patch.object(mod, "_registry_doc", return_value=lineage),
        mock.patch.object(contract_rules, "role_table", return_value=table),
    ):
        assert "the roles first_part and second_part and third_part" in mod._generated_header()
        probes = mod.generate()["ops_tables"]["ops_recommendations"]["monitor_closed_probes"]
        assert probes == {name: [f"bin/x -m {name} --assert-clear"] for name in made_up}
        made_up["second_part"].unlink()
        assert list(mod.generate()["ops_tables"]["ops_recommendations"]["monitor_closed_probes"]) == [
            "first_part",
            "third_part",
        ]
        made_up["first_part"].unlink()
        with pytest.raises(ValueError, match="first_part"):
            mod.generate()


def test_unregistered_module_load_still_generates() -> None:
    mod = _load("never_registered_in_sys_modules")
    assert mod._output_path() == mod._OUTPUT_PATH
    assert mod.generate()["ops_tables"]


@pytest.mark.parametrize("error", [PathRoleError("bad table"), ProjectRootNotFound("no root")])
def test_drift_check_reports_role_error(error: Exception) -> None:
    import scripts.schema_to_field_semantics as gen

    failed: list[str] = []
    with mock.patch.object(gen, "role", side_effect=error):
        drift.validate_field_semantics_drift(failed)
    assert len(failed) == 1
    assert failed[0].startswith("Field semantics drift gate:")


def test_readers_hold_no_old_literal() -> None:
    for rel in (
        "scripts/schema_to_field_semantics.py",
        "scripts/checks/ops_governance/validate_field_semantics_drift.py",
        "scripts/checks/ops_governance/validate_reconcile_pending_gate.py",
        "scripts/telemetry_capture/verify_due.py",
        "scripts/telemetry_capture/producer.py",
        "scripts/telemetry_verify/compare.py",
        "scripts/ops_portal/execution_plans.py",
        "scripts/checks/contracts/validate_maintenance_policy_matrix.py",
        "scripts/convergence_health/code_drift.py",
    ):
        text = (_ROOT / rel).read_text(encoding="utf-8")
        assert "lambda/ducklake/field_semantics" not in text, rel
        assert '"lambda" / "ducklake"' not in text, rel
        if rel.endswith("code_drift.py"):
            assert "config/lambda/ducklake" not in text, rel


def _role_mismatches(entries: tuple[Entry, ...], roles: dict[str, str]) -> list[str]:
    problems: list[str] = []
    named: set[str] = set()
    for entry in entries:
        for glob in registry.entry_globs(entry) or ():
            role_name = _ROLE_BY_BASENAME.get(glob.rsplit("/", 1)[-1])
            if role_name is None:
                continue
            named.add(role_name)
            if glob != roles[role_name]:
                problems.append(f"{entry.name}: {glob} != {roles[role_name]} ({role_name})")
    problems.extend(f"no manifest entry names role {r}" for r in roles if r not in named)
    return problems


def _entries() -> tuple[Entry, ...]:
    return tuple(e for m in _MANIFESTS for e in m.ENTRIES)


def test_manifest_globs_equal_their_roles() -> None:
    roles = {name: role_rel(name) for name in _ROLE_BY_BASENAME.values()}
    assert _role_mismatches(_entries(), roles) == []


def test_role_mismatch_detected() -> None:
    old = "config/lambda/ducklake/field_semantics.yaml"
    entry = Entry(name="probe", module="m", attr="a", pre_globs=(old,))
    problems = _role_mismatches(
        (entry,),
        {
            "field_semantics": "config/ops_verbs/field_semantics.yaml",
            "field_semantics_static": "x/field_semantics.static.yaml",
        },
    )
    assert any("probe" in p for p in problems)
    assert any("field_semantics_static" in p for p in problems)


def _lambda_copy_mismatches(default_rel: str, message: str, roles: dict[str, str]) -> list[str]:
    problems: list[str] = []
    if default_rel != roles["field_semantics"]:
        problems.append(f"loader default {default_rel} != {roles['field_semantics']} (field_semantics)")
    if roles["field_semantics_static"] not in message:
        problems.append(f"maintenance-scope message does not name {roles['field_semantics_static']} (field_semantics_static)")
    return problems


def _maintenance_scope_message() -> str:
    from src.common.ducklake_maintenance_scope import DuckLakeMaintenanceScopeError, load_policy

    with pytest.raises(DuckLakeMaintenanceScopeError) as caught:
        load_policy({})
    return str(caught.value)


def test_lambda_copies_equal_their_roles() -> None:
    from src.common.ducklake_scd2_schema import _DEFAULT_FIELD_SEMANTICS_PATH

    roles = {name: role_rel(name) for name in _ROLE_BY_BASENAME.values()}
    default_rel = _DEFAULT_FIELD_SEMANTICS_PATH.relative_to(_ROOT).as_posix()
    assert _lambda_copy_mismatches(default_rel, _maintenance_scope_message(), roles) == []


def test_lambda_copy_mismatch_detected() -> None:
    problems = _lambda_copy_mismatches(
        "config/lambda/ducklake/field_semantics.yaml",
        "edit config/lambda/ducklake/field_semantics.static.yaml",
        {
            "field_semantics": "config/ops_verbs/field_semantics.yaml",
            "field_semantics_static": "config/ops_verbs/field_semantics.static.yaml",
        },
    )
    assert len(problems) == 2


@pytest.mark.parametrize("role_name", ["field_semantics", "field_semantics_static"])
def test_moved_schema_stays_inside_the_executor_boundary(role_name: str) -> None:
    from scripts.ops_portal.risk_scoring import load_capabilities

    patterns = load_capabilities()["boundary_patterns"]
    rel = role_rel(role_name)
    assert any(pattern in rel for pattern in patterns), (rel, patterns)
