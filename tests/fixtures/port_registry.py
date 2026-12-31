"""The port registry as tests change it: one document, as _port_registry joins it, written back to its two files (rec-7808)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from scripts.checks.contracts import _port_registry

PORTS_REL = "docs/contracts/ports.yaml"
STATUS_REL = "ontheloop/ports/build_status.yaml"
_BUILT = ("status", "location", "owning_item")


def split(registry: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(contract, build status) of a joined registry: what join() takes apart again."""
    contract = json.loads(json.dumps(registry))  # not deepcopy: a port listed twice must not share its adapters
    ports: dict[str, Any] = {}
    status = {"ports": ports, "coupling_findings": contract.pop("coupling_findings", [])}
    for port in contract["ports"]:
        entry = ports.setdefault(port["id"], {})
        entry["adapters"] = {a["id"]: {k: a.pop(k) for k in _BUILT if k in a} for a in port["adapters"]}
        if oracle := port.get("oracle"):
            entry["oracle"] = {"status": oracle.pop("status")}
            if oracle["kind"] == "harness":
                entry["oracle"]["owning_item"] = oracle.pop("ref")
        if "conformance_suite" in port:
            entry["conformance_suite"] = port.pop("conformance_suite")
    return contract, status


def write(root: Path, registry: dict[str, Any]) -> None:
    for rel, doc in zip((PORTS_REL, STATUS_REL), split(registry), strict=True):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def change(root: Path, edit: Callable[[dict[str, Any]], None]) -> None:
    registry = _port_registry.load(root)
    edit(registry)
    write(root, registry)
