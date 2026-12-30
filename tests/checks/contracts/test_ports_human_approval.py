"""The human_approval port registration on the real tree (rec-6262)."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks.contracts import _port_registry
from tests.fixtures.decision_entry import decision_entry

_REPO = Path(__file__).resolve().parents[3]


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def _ports() -> dict:
    return _port_registry.load()


def _one(rows: list[dict], row_id: str) -> dict:
    matches = [row for row in rows if row["id"] == row_id]
    assert len(matches) == 1, f"expected exactly one row {row_id}"
    return matches[0]


def _port_decision() -> int:
    owner = _one(_ports()["coupling_findings"], "PC-21")["owning_item"]
    prefix, _, number = owner.partition("-")
    assert prefix == "dec"
    return int(number)


def test_human_approval_port_names_github_environment_adapter() -> None:
    port = _one(_ports()["ports"], "human_approval")
    assert "read_approval" in port["required_verbs"]
    adapter = _one(port["adapters"], "github_environment")
    assert (adapter["tier"], adapter["status"]) == ("supported", "implemented")
    assert (_REPO / adapter["location"]).exists()
    if port["oracle"] is None:
        assert "Decision 233 clause 4" in port["oracle_gap"]
    if port["conformance_suite"]["status"] == "pending":
        assert port["conformance_suite"]["owning_item"]


def test_pc21_accepts_the_github_hosting_coupling() -> None:
    row = _one(_ports()["coupling_findings"], "PC-21")
    assert {"human_approval", "change_surface"} <= set(row["ports"])
    assert row["status"] == "accepted"
    number = _port_decision()
    entry = decision_entry(_read("docs/DECISIONS.md"), number)
    heading = entry.splitlines()[0]
    assert "Human approval is a port" in heading


def test_ns9_names_the_port_and_its_decision() -> None:
    principle = _one(yaml.safe_load(_read("docs/contracts/north-star.yaml"))["principles"], "NS.9")
    detail = " ".join(principle["detail"].split())
    assert "human_approval" in detail
    assert "out of any agent's reach" in detail
    assert _port_decision() in principle["carried_by"]
