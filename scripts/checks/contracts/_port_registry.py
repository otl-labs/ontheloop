"""The port registry as one document again: ports.yaml joined with what this repository has built of it (rec-7808).

The contract ships, so it holds what is true of On The Loop anywhere: ports, verbs, adapters, tiers, clouds and oracle kinds.
The file of role port_build_status holds this repository's own side: adapter status with its location or owner, oracle status,
conformance suites and coupling findings. join() puts them together in the shape every rule and reader uses. It refuses a key
on the wrong side, an entry with no counterpart and a counterpart with no entry, and parse() refuses a key written twice, so
neither file can lose a row unseen.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import contract_rel, current, role_rel
from scripts.paths.roles import _LOADER as _UNIQUE_KEYS

CONTRACT = "ports.yaml"
ROLE = "port_build_status"
_FILE_KEYS = {"ports", "coupling_findings"}
_PORT_KEYS = {"adapters", "oracle", "conformance_suite"}
_ADAPTER_KEYS = {"status", "location", "owning_item"}
_ORACLE_KEYS = {"status", "owning_item"}


class PortRegistryError(ValueError):
    """The two files do not make one registry."""


def _rows(value: object) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def parse(text: str) -> Any:
    """The text of either file. A key written twice is a YAMLError: a plain load would keep the last one and drop the other."""
    return yaml.load(text, Loader=_UNIQUE_KEYS)  # noqa: S506 -- a SafeLoader subclass


def holds_build_status(contract: object) -> bool:
    """Whether a contract is in the form it had before rec-7808, with each adapter's status inside it."""
    ports = _rows(contract.get("ports")) if isinstance(contract, dict) else []
    return any("status" in adapter for port in ports for adapter in _rows(port.get("adapters")))


def _shape(value: object, allowed: set[str] | None, where: str, errs: list[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        errs.append(f"{where} is not a mapping")
        return {}
    if allowed is not None:
        errs += [f"{where} holds {key!r}, which is not one of {sorted(allowed)}" for key in value if key not in allowed]
    return value


def _paired(declared: list[Any], entries: dict[Any, Any], where: str, errs: list[str]) -> None:
    errs += [f"{where}: no entry for {name!r}" for name in dict.fromkeys(declared) if name not in entries]
    errs += [f"{where}: {name!r} is not in {contract_rel(CONTRACT)}" for name in entries if name not in declared]


def _moved(node: dict[str, Any], keys: set[str], where: str, errs: list[str]) -> None:
    home = role_rel(ROLE)
    errs += [f"{contract_rel(CONTRACT)}: {where} holds {key!r}, which belongs in {home}" for key in sorted(keys & set(node))]


def _join_port(port: dict[str, Any], entry: dict[str, Any], where: str, errs: list[str]) -> None:
    pid = port.get("id")
    adapters = _rows(port.get("adapters"))
    built = _shape(entry.get("adapters"), None, f"{where}.adapters", errs)
    _paired([a.get("id") for a in adapters], built, f"{where}.adapters", errs)
    for adapter in adapters:
        _moved(adapter, _ADAPTER_KEYS, f"port {pid} adapter {adapter.get('id')}", errs)
        if adapter.get("id") in built:
            adapter.update(_shape(built[adapter["id"]], _ADAPTER_KEYS, f"{where}.adapters.{adapter['id']}", errs))
    oracle = port.get("oracle")
    if isinstance(oracle, dict):
        _moved(oracle, _ORACLE_KEYS, f"port {pid} oracle", errs)
        own = dict(_shape(entry.get("oracle"), _ORACLE_KEYS, f"{where}.oracle", errs))
        if oracle.get("kind") == "harness":
            _moved(oracle, {"ref"}, f"port {pid} harness oracle", errs)
            if "owning_item" in own:
                own["ref"] = own.pop("owning_item")
        elif "owning_item" in own:
            errs.append(f"{where}.oracle names an owning_item, but the oracle is one of the port's adapters")
        oracle.update(own)
    elif "oracle" in entry:
        errs.append(f"{where}.oracle: the port has no oracle in {contract_rel(CONTRACT)}")
    if "conformance_suite" in entry:
        port["conformance_suite"] = entry["conformance_suite"]
    else:
        errs.append(f"{where}: no conformance_suite")


def join(contract: object, status: object) -> dict[str, Any]:
    """The registry in one document. Raises PortRegistryError naming every reason the two sides do not fit."""
    home, errs = role_rel(ROLE), list[str]()
    if not isinstance(contract, dict) or not isinstance(contract.get("ports"), list):
        raise PortRegistryError(f"{contract_rel(CONTRACT)} has no ports list")
    joined = copy.deepcopy(contract)
    own = copy.deepcopy(_shape(status, _FILE_KEYS, home, errs))
    _moved(joined, {"coupling_findings"}, "the contract", errs)
    entries = own.get("ports")
    if not isinstance(entries, dict) or not isinstance(own.get("coupling_findings"), list):
        raise PortRegistryError(f"{home} must hold a ports mapping and a coupling_findings list")
    ports = _rows(joined["ports"])
    named = [node.get("id") for port in ports for node in (port, *_rows(port.get("adapters")))]
    if not all(isinstance(name, str) for name in named):
        raise PortRegistryError(f"{contract_rel(CONTRACT)}: a port or adapter has no id, or one that is not text")
    _paired([port.get("id") for port in ports], entries, f"{home}: ports", errs)
    for port in ports:
        pid = port.get("id")
        _moved(port, {"conformance_suite"}, f"port {pid}", errs)
        if pid in entries:
            where = f"{home}: ports.{pid}"
            _join_port(port, _shape(entries[pid], _PORT_KEYS, where, errs), where, errs)
    if errs:
        raise PortRegistryError("; ".join(errs))
    joined["coupling_findings"] = own["coupling_findings"]
    return joined


def load(root: Path | None = None) -> dict[str, Any]:
    """The joined registry of a work tree. Raises OSError or a ValueError when either file cannot be read."""
    base = root if root is not None else current().project_root
    docs = []
    for rel in (contract_rel(CONTRACT), role_rel(ROLE)):
        try:
            docs.append(parse((base / rel).read_text(encoding="utf-8")))
        except yaml.YAMLError as exc:
            raise PortRegistryError(f"{rel} does not parse: {exc}") from exc
    return join(*docs)
