"""The port registry ships without this repository's build status, and the two files join to one registry (rec-7808)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import _manifest as contracts_manifest
from scripts.checks.contracts import _port_registry, release_table
from scripts.checks.misc import _manifest as misc_manifest
from scripts.paths import role_rel
from scripts.release import shipped_contract
from tests.fixtures import port_registry

_REPO = Path(__file__).resolve().parents[3]
_STATUS = port_registry.STATUS_REL


def _halves() -> tuple[dict[str, Any], dict[str, Any]]:
    contract, status = (
        yaml.safe_load((_REPO / rel).read_text(encoding="utf-8"))
        for rel in (port_registry.PORTS_REL, port_registry.STATUS_REL)
    )
    return contract, status


def _port(contract: dict[str, Any], port_id: str) -> dict[str, Any]:
    return next(p for p in contract["ports"] if p["id"] == port_id)


def test_the_contract_ships_without_this_repositorys_build_status() -> None:
    table = release_table.load(_REPO / release_table.CONTRACT_REL)
    text = shipped_contract.shipped_contract("ports.yaml")
    assert shipped_contract.own_names(text, table, name="ports.yaml") == []
    shipped = yaml.safe_load(text)
    assert "coupling_findings" not in shipped and len(shipped["ports"]) >= 14
    for port in shipped["ports"]:
        assert "conformance_suite" not in port
        for node in (*port["adapters"], port["oracle"] or {}):
            assert not {"status", "location", "owning_item"} & set(node), (port["id"], node)


@pytest.mark.parametrize(
    ("edit", "where"),
    [
        (lambda c: c.update(coupling_findings=[]), "coupling_findings"),
        (lambda c: _port(c, "catalog").update(conformance_suite={"status": "present"}), "conformance_suite"),
        (lambda c: _port(c, "catalog")["adapters"][0].update(status="pending"), "adapters.0.status"),
        (lambda c: _port(c, "catalog")["adapters"][0].update(location="src/"), "adapters.0.location"),
        (lambda c: _port(c, "catalog")["adapters"][0].update(owning_item="x"), "adapters.0.owning_item"),
        (lambda c: _port(c, "catalog")["oracle"].update(status="pending"), "oracle.status"),
        (lambda c: _port(c, "orchestration_host")["oracle"].update(owning_item="x"), "oracle.owning_item"),
    ],
)
def test_a_build_status_key_does_not_come_back_into_the_shipped_contract(
    edit: Callable[[dict[str, Any]], None], where: str
) -> None:
    contract, _status = _halves()
    edit(contract)
    with pytest.raises(shipped_contract.NotShippable, match=rf"own block at \S*{where}"):
        shipped_contract.shipped_form("ports.yaml", yaml.safe_dump(contract, sort_keys=False))


def test_the_file_is_where_its_role_says() -> None:
    assert role_rel(_port_registry.ROLE) == _STATUS


def test_joining_and_splitting_are_each_others_reverse() -> None:
    contract, status = _halves()
    before = copy.deepcopy((contract, status))
    registry = _port_registry.join(contract, status)
    assert (contract, status) == before, "join changes neither input"
    assert port_registry.split(registry) == before
    harness = _port(registry, "orchestration_host")["oracle"]
    assert harness["ref"] == status["ports"]["orchestration_host"]["oracle"]["owning_item"] and "owning_item" not in harness


_MISFITS: list[tuple[str, Callable[[dict[str, Any], dict[str, Any]], object], str]] = [
    ("port_without_entry", lambda c, s: s["ports"].pop("secrets"), f"{_STATUS}: ports: no entry for 'secrets'"),
    ("entry_without_port", lambda c, s: s["ports"].update(nope={}), "'nope' is not in docs/contracts/ports.yaml"),
    ("adapter_without_entry", lambda c, s: s["ports"]["catalog"]["adapters"].pop("local_file"), "no entry for 'local_file'"),
    (
        "entry_without_adapter",
        lambda c, s: s["ports"]["catalog"]["adapters"].update(gone={"status": "pending", "owning_item": "rec-1"}),
        "ports.catalog.adapters: 'gone' is not in docs/contracts/ports.yaml",
    ),
    ("no_suite", lambda c, s: s["ports"]["catalog"].pop("conformance_suite"), "ports.catalog: no conformance_suite"),
    ("no_oracle_entry", lambda c, s: s["ports"]["catalog"].pop("oracle"), "ports.catalog.oracle is not a mapping"),
    ("oracle_of_a_gap", lambda c, s: s["ports"]["run_persona"].update(oracle={"status": "present"}), "the port has no oracle"),
    ("adapter_oracle_owner", lambda c, s: s["ports"]["catalog"]["oracle"].update(owning_item="rec-1"), "names an owning_item"),
    ("tier_in_status", lambda c, s: s["ports"]["catalog"]["adapters"]["local_file"].update(tier="supported"), "holds 'tier'"),
    ("verbs_in_status", lambda c, s: s["ports"]["catalog"].update(required_verbs=["x"]), "holds 'required_verbs'"),
    ("semantics_in_status", lambda c, s: s.update(semantics={}), "holds 'semantics'"),
    ("entry_not_a_mapping", lambda c, s: s["ports"].update(catalog=None), "ports.catalog is not a mapping"),
    (
        "adapters_not_a_mapping",
        lambda c, s: s["ports"]["catalog"].update(adapters=[]),
        "ports.catalog.adapters is not a mapping",
    ),
    (
        "adapter_not_a_mapping",
        lambda c, s: s["ports"]["catalog"]["adapters"].update(local_file=1),
        "local_file is not a mapping",
    ),
    ("findings_in_contract", lambda c, s: c.update(coupling_findings=[]), f"'coupling_findings', which belongs in {_STATUS}"),
    (
        "suite_in_contract",
        lambda c, s: _port(c, "catalog").update(conformance_suite={}),
        f"port catalog holds 'conformance_suite', which belongs in {_STATUS}",
    ),
    (
        "status_in_contract",
        lambda c, s: _port(c, "catalog")["adapters"][0].update(status="pending"),
        f"port catalog adapter local_file holds 'status', which belongs in {_STATUS}",
    ),
    (
        "oracle_status_in_contract",
        lambda c, s: _port(c, "catalog")["oracle"].update(status="pending"),
        f"port catalog oracle holds 'status', which belongs in {_STATUS}",
    ),
    ("port_without_id", lambda c, s: _port(c, "catalog").pop("id"), "a port or adapter has no id"),
    ("adapter_id_no_text", lambda c, s: _port(c, "catalog")["adapters"][0].update(id=["x"]), "or one that is not text"),
    (
        "harness_ref_in_contract",
        lambda c, s: _port(c, "orchestration_host")["oracle"].update(ref="rec-1"),
        f"port orchestration_host harness oracle holds 'ref', which belongs in {_STATUS}",
    ),
]


@pytest.mark.parametrize(("edit", "message"), [(e, m) for _, e, m in _MISFITS], ids=[i for i, _, _ in _MISFITS])
def test_halves_that_do_not_fit_are_refused(edit: Callable[[dict[str, Any], dict[str, Any]], object], message: str) -> None:
    contract, status = _halves()
    edit(contract, status)
    with pytest.raises(_port_registry.PortRegistryError) as caught:
        _port_registry.join(contract, status)
    assert message in str(caught.value)


@pytest.mark.parametrize(
    "status", [None, [], {}, {"ports": {}}, {"ports": [], "coupling_findings": []}, {"coupling_findings": []}]
)
def test_an_empty_or_misshapen_file_is_refused(status: object) -> None:
    contract, _status = _halves()
    with pytest.raises(_port_registry.PortRegistryError, match="must hold a ports mapping and a coupling_findings list"):
        _port_registry.join(contract, status)


@pytest.mark.parametrize("contract", [None, [], {}, {"ports": {}}])
def test_a_contract_without_ports_is_refused(contract: object) -> None:
    with pytest.raises(_port_registry.PortRegistryError, match="has no ports list"):
        _port_registry.join(contract, {"ports": {}, "coupling_findings": []})


def test_a_file_that_cannot_be_read_is_never_an_empty_one(tmp_path: Path) -> None:
    port_registry.write(tmp_path, _port_registry.load(_REPO))
    (tmp_path / _STATUS).write_text("a: [", encoding="utf-8")
    with pytest.raises(_port_registry.PortRegistryError, match=f"{_STATUS} does not parse"):
        _port_registry.load(tmp_path)
    (tmp_path / _STATUS).unlink()
    with pytest.raises(FileNotFoundError):
        _port_registry.load(tmp_path)


@pytest.mark.parametrize("rel", [port_registry.PORTS_REL, _STATUS])
def test_a_key_written_twice_is_refused(tmp_path: Path, rel: str) -> None:
    port_registry.write(tmp_path, _port_registry.load(_REPO))
    with (tmp_path / rel).open("a", encoding="utf-8") as file:
        file.write("ports: {}\n")
    with pytest.raises(_port_registry.PortRegistryError, match=f"{rel} does not parse: duplicate key 'ports'"):
        _port_registry.load(tmp_path)


def test_only_the_older_form_holds_the_build_status() -> None:
    contract, status = _halves()
    assert not _port_registry.holds_build_status(contract)
    assert _port_registry.holds_build_status(_port_registry.join(contract, status))
    others: tuple[object, ...] = (None, [], {}, {"ports": None})
    assert not any(_port_registry.holds_build_status(doc) for doc in others)


@pytest.mark.parametrize(
    ("manifest", "check"),
    [(contracts_manifest, "validate_ports_contract"), (misc_manifest, "validate_schedule_register")],
)
def test_a_change_to_the_file_runs_the_checks_that_read_it(manifest: Any, check: str) -> None:
    (entry,) = [e for e in manifest.ENTRIES if e.name == check]
    assert f"role:{_port_registry.ROLE}" in entry.pre_globs
