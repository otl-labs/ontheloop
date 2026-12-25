"""Mirror home for scripts/ops_portal/closure_basis.py: the record kinds update_rec's gate accepts (rec-6736)."""

from __future__ import annotations

import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.ops_portal.closure_basis import (
    CI_RCA_MONITOR_FILE,
    MAX_REF,
    MONITOR_CLEARED,
    SYNTHETIC_PROBE,
    SYNTHETIC_PROBE_FINGERPRINT,
    attested_record_for,
    attested_refusal,
    basis_record_for,
    basis_refusal,
)
from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused
from scripts.ops_portal.registered_probes import _registered_probes, registered_probe
from scripts.paths import current

_REPO = current().project_root
_BUILDERS = {"scripts/ops_portal/closure_basis.py", "scripts/ops_portal/closure_verdict.py"}


def _ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _ci_rca(ctx: dict) -> dict:
    return {"source": "ci_rca", "created_timestamp": _ago(90), "context_v2_json": json.dumps(ctx)}


_CASES = [
    pytest.param(
        _ci_rca({"last_seen": _ago(60)}),
        _ci_rca({"last_seen": _ago(1)}),
        basis_record_for("rec-1"),
        id="stale_no_recurrence",
    ),
    pytest.param(
        _ci_rca({"fingerprint": SYNTHETIC_PROBE_FINGERPRINT}),
        _ci_rca({"fingerprint": "a" * 64}),
        basis_record_for("rec-1", SYNTHETIC_PROBE),
        id="synthetic_probe",
    ),
    pytest.param(
        {},
        {},
        attested_record_for("rec-1", "chat-ok-1", "superseded"),
        id="operator_approval",
    ),
]


@pytest.mark.parametrize("matching,other,record", _CASES)
def test_each_record_kind_closes_through_update_rec(matching: dict, other: dict, record: dict) -> None:
    pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")
    from scripts.ops_data_portal import update_rec
    from tests.fixtures.ops_rec_rows import reader_rec_row

    bad = record if other or "attested" not in record else {**record, "approval_ref": "two words"}
    for row, supplied, lands in ((matching, record, True), (other, bad, False)):
        with (
            patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=reader_rec_row(id="rec-1", **row)),
            patch("scripts.ops_data_portal._ducklake_write", return_value={"ok": True}) as write,
            patch("scripts.ops_data_portal._sync_table"),
        ):
            if lands:
                assert update_rec("rec-1", {"status": "closed"}, acceptance_verdict=supplied)
            else:
                with pytest.raises(AcceptanceVerdictRefused):
                    update_rec("rec-1", {"status": "closed"}, acceptance_verdict=supplied)
        assert write.call_count == int(lands)


def test_synthetic_probe_refused_for_other_source_or_fingerprint() -> None:
    probe = {"fingerprint": SYNTHETIC_PROBE_FINGERPRINT}
    assert basis_refusal(SYNTHETIC_PROBE, {"source": "ci_rca"}, probe) is None
    assert "not ci_rca" in str(basis_refusal(SYNTHETIC_PROBE, {"source": "planning"}, probe))
    for ctx in ({}, {"fingerprint": "a" * 64}):
        assert "fingerprint" in str(basis_refusal(SYNTHETIC_PROBE, {"source": "ci_rca"}, ctx))


def _census_monitor_sources() -> dict:
    """The census's MONITOR_SOURCES, read as a literal: a test module never imports another one."""
    tree = ast.parse((_REPO / "tests" / "test_machine_closer_census.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "MONITOR_SOURCES":
            return ast.literal_eval(node.value)
    raise AssertionError("the census names no MONITOR_SOURCES")


_PROBE_ROWS = [
    (source, f"{_registered_probes(source)[0]} x") for sources in _census_monitor_sources().values() for source in sources
]


@pytest.mark.parametrize("source,acceptance", _PROBE_ROWS)
def test_monitor_cleared_accepts_a_registered_probe_row(source: str, acceptance: str) -> None:
    row = {"source": source, "acceptance": acceptance, "file": CI_RCA_MONITOR_FILE}
    assert basis_refusal(MONITOR_CLEARED, row, {}) is None


@pytest.mark.parametrize("acceptance", [None, "", "grep -q x y", "true && false"])
def test_monitor_cleared_refuses_an_unregistered_acceptance(acceptance: object) -> None:
    row = {"source": "cost_reconciliation", "acceptance": acceptance}
    assert "registered" in str(basis_refusal(MONITOR_CLEARED, row, {}))


def test_monitor_cleared_refuses_another_sources_probe() -> None:
    row = {"source": "cost_reconciliation", "acceptance": _registered_probes("actions_capacity")[0]}
    assert "registered" in str(basis_refusal(MONITOR_CLEARED, row, {}))


def test_monitor_cleared_ci_rca_needs_the_monitor_file() -> None:
    probe = registered_probe("ci_rca", "--assert-dedup-clear")
    row = {"source": "ci_rca", "acceptance": probe, "file": "scripts/validate.py"}
    assert CI_RCA_MONITOR_FILE in str(basis_refusal(MONITOR_CLEARED, row, {}))
    assert basis_refusal(MONITOR_CLEARED, {**row, "file": CI_RCA_MONITOR_FILE}, {}) is None


@pytest.mark.parametrize("basis", ["vibes", "", None, ["stale_no_recurrence"]])
def test_unknown_basis_refused(basis: object) -> None:
    assert "unknown basis" in str(basis_refusal(basis, {"source": "ci_rca"}, {}))


_GOOD = attested_record_for("rec-1", "chat-ok-1", "superseded")


@pytest.mark.parametrize(
    "record",
    [
        pytest.param({k: v for k, v in _GOOD.items() if k != "closure_verdict"}, id="missing-key"),
        pytest.param({**_GOOD, "extra": "x"}, id="extra-key"),
        pytest.param({**_GOOD, "basis": "stale_no_recurrence"}, id="basis-beside"),
        pytest.param({**_GOOD, "attested": "vibes"}, id="unknown-attestation"),
        pytest.param({**_GOOD, "approval_ref": "two words"}, id="whitespace"),
        pytest.param({**_GOOD, "approval_ref": "x" * (MAX_REF + 1)}, id="over-long"),
        pytest.param({**_GOOD, "approval_ref": ""}, id="empty-ref"),
        pytest.param({**_GOOD, "approval_ref": 7}, id="non-str-ref"),
        pytest.param({**_GOOD, "closure_verdict": ""}, id="empty-verdict"),
    ],
)
def test_attested_refusal(record: dict) -> None:
    assert attested_refusal(record)
    assert attested_refusal(_GOOD) is None


def _attested_builders(root: Path) -> set[str]:
    found = set()
    for top in ("scripts", "src"):
        for path in (root / top).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                calls = isinstance(node, ast.Call) and (
                    getattr(node.func, "id", None) == "attested_record_for"
                    or getattr(node.func, "attr", None) == "attested_record_for"
                )
                displays = isinstance(node, ast.Dict) and any(
                    isinstance(k, ast.Constant) and k.value == "attested" for k in node.keys
                )
                if calls or displays:
                    found.add(path.relative_to(root).as_posix())
    return found


def test_only_the_cli_builds_an_attested_record(tmp_path: Path) -> None:
    assert _attested_builders(_REPO) == _BUILDERS
    planted = tmp_path / "scripts" / "third.py"
    planted.parent.mkdir(parents=True)
    planted.write_text('record = {"attested": "operator_approval"}\n', encoding="utf-8")
    assert _attested_builders(tmp_path) == {"scripts/third.py"}


def test_fingerprint_matches_the_dedup_probe_workflow() -> None:
    workflow = (_REPO / ".github" / "workflows" / "dedup-probe.yml").read_text(encoding="utf-8")
    assert "SYNTHETIC_PROBE_FINGERPRINT" in workflow and "hashlib" not in workflow
