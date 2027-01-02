"""Mirror home for scripts/ops_portal/closure_basis.py: the record kinds update_rec's gate accepts (rec-6736)."""

from __future__ import annotations

import ast
import json
import re
import subprocess  # noqa: S404 -- one read-only git ls-files
from datetime import datetime, timedelta, timezone
from typing import Callable
from unittest.mock import MagicMock, patch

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
from scripts.ops_portal.registered_probes import _registered_probes, monitor_closes_prefix, registered_probe
from scripts.paths import current, role_rel

_REPO = current().project_root
_BUILDER_NAME = re.compile(
    r"attested_record_for|cli_close_basis|approval_ref(?![a-z])|_attested_keys|(?<=['\"])attested(?=['\"])",
    re.IGNORECASE,
)
_BUILDERS = {
    "scripts/ops_portal/cli.py": {"approval_ref", "cli_close_basis"},
    "scripts/ops_portal/closure_basis.py": {"approval_ref", "attested", "attested_record_for"},
    "scripts/ops_portal/closure_verdict.py": {"approval_ref", "attested_record_for", "cli_close_basis"},
    "src/row_rules/closure_record.py": {"_attested_keys", "approval_ref", "attested"},
}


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


def _monitor_closes() -> dict[str, list[str]]:
    from scripts.ops_portal.rec_write_guidance import load_source_registry

    return {e["canonical_id"]: e["monitor_closes"] for e in load_source_registry() if "monitor_closes" in e}


_PROBE_ROWS = [
    (source, " ".join([*monitor_closes_prefix(_registered_probes(source), source, item), "x"]))
    for source, items in _monitor_closes().items()
    for item in items
]


@pytest.mark.parametrize("source,acceptance", _PROBE_ROWS)
def test_monitor_cleared_accepts_a_registered_probe_row(source: str, acceptance: str) -> None:
    row = {"source": source, "acceptance": acceptance, "file": CI_RCA_MONITOR_FILE}
    assert basis_refusal(MONITOR_CLEARED, row, {}) is None


def _file_backlog() -> None:
    from scripts.backlog_health import escalate as mod

    with patch.object(mod, "build_findings", return_value={source: ["rec-1"] for source in mod.ALL_SOURCES}):
        mod.run_all_episodes({}, {}, [])


def _file_probe_health() -> None:
    from scripts.ci_rca import probe_health as mod

    mod.escalate(100, 100, 1.0, [])


def _file_dedup_gauge() -> None:
    from scripts.preflight import ci_rca_gauges as mod

    with patch.object(mod, "_build_dedup_effectiveness_context", return_value="c"):
        mod.escalate_dedup_effectiveness({"total_fingerprinted": 100, "effectiveness": 0.0}, [])


def _file_capacity() -> None:
    from scripts.ci import actions_capacity_alarm as mod

    contract = MagicMock(trigger_response="r")
    contract.validity.min_evaluated_hours_24h = 1
    mod.act(MagicMock(verdict="red_measured"), [], contract, datetime.now(timezone.utc), "u", rows=[])


def _file_batch() -> None:
    from scripts.ci import batch_alarm as mod

    record = {"head": "h", "alarm_fields": "readable", "range_status": "resolved", "aborted": ["a" * 40], "last_green": None}
    mod.act(record, main_validate_result="failure", plans_only="false", run_attempt=1, run_url="u", rows=[])
    census = {"ids": ["rec-1"], "entries": [], "covers": True}
    mod.act_unclosed(census, None, "h", 0.0, "u", rows=[], reader=MagicMock(named=MagicMock(return_value=[])))


def _file_convergence() -> None:
    from scripts.convergence_health.assess import HealthVerdict
    from scripts.convergence_health.escalate import escalate

    escalate(HealthVerdict(status="red", red_age_hours=0.0, unapplied_backlog=1, severity="high"), open_recs=[])


def _file_code_drift() -> None:
    from scripts.convergence_health import code_drift as mod

    with (
        patch.object(mod, "ducklake_stale_functions", return_value=(["f"], "sha", "")),
        patch.object(mod, "prod_stale_functions", return_value=(["f"], "sha", "")),
    ):
        mod.detect_ducklake_code_drift(open_recs=[])
        mod.detect_prod_code_drift(open_recs=[])


def _file_column_drift() -> None:
    from scripts.convergence_health import column_drift as mod

    with patch.object(mod, "measure", return_value=mod.ColumnDrift(("ops.t: column c is live, not declared",), ())):
        mod.detect_column_drift(open_recs=[])


def _file_dispatch() -> None:
    from scripts.convergence_health import dispatch_integrity as mod

    with patch.object(mod, "assess", return_value={cls: ("blind", []) for cls in mod.BREACH_CLASSES}):
        mod.run_tick(MagicMock(), "u", rows=[])


def _file_cost() -> None:
    from scripts import cost_reconciliation as mod

    with patch.object(mod, "find_open_cost_rec_for", return_value=None):
        mod.reconcile(
            str(_REPO / "tests/fixtures/cost_reconciliation/snapshot_tripped.json"),
            "2026-06",
            config_path=str(_REPO / mod.default_config_path()),
        )


def _file_decision_census() -> None:
    from scripts.checks.decisions import append_only_census_recs as mod

    entry = {"merge": "a" * 40, "pr": None, "decisions": []}
    mod.run({"open": [entry], "replayed": [], "ledger_defects": ["d"]}, [])


# One driver per monitor the census lists: it takes the monitor's own file path, so each row is the one the monitor files.
_FILERS: dict[str, Callable[[], None]] = {
    "scripts/backlog_health/escalate.py": _file_backlog,
    "scripts/ci_rca/probe_health.py": _file_probe_health,
    "scripts/preflight/ci_rca_gauges.py": _file_dedup_gauge,
    "scripts/ci/actions_capacity_alarm.py": _file_capacity,
    "scripts/ci/batch_alarm.py": _file_batch,
    "scripts/convergence_health/escalate.py": _file_convergence,
    "scripts/convergence_health/code_drift.py": _file_code_drift,
    "scripts/convergence_health/column_drift.py": _file_column_drift,
    "scripts/convergence_health/dispatch_integrity.py": _file_dispatch,
    "scripts/cost_reconciliation.py": _file_cost,
    "scripts/checks/decisions/append_only_census_recs.py": _file_decision_census,
}


def _filed_by(module: str) -> list[dict]:
    with patch("scripts.ops_data_portal.file_rec", return_value="rec-1") as filed:
        _FILERS[module]()
    return [call.args[0] for call in filed.call_args_list]


def test_each_monitor_filing_passes_monitor_cleared() -> None:
    census = _census_monitor_sources()
    assert set(_FILERS) == set(census)
    for module in _FILERS:
        rows = _filed_by(module)
        assert {row["source"] for row in rows} == set(census[module]), module
        for row in rows:
            assert basis_refusal(MONITOR_CLEARED, row, {}) is None, f"{module} files {row['acceptance']!r}"


def test_monitor_cleared_breadth_is_decided() -> None:
    from scripts.convergence_health.dispatch_integrity import BLIND, BREACH_CLASSES, acceptance_for
    from scripts.ops_portal.rec_write_guidance import load_source_registry

    closes = _monitor_closes()
    assert set(closes) == {source for sources in _census_monitor_sources().values() for source in sources}
    filed = [(row["source"], row["acceptance"].split()) for module in _FILERS for row in _filed_by(module)]
    for source, items in closes.items():
        for item in items:
            prefix = monitor_closes_prefix(_registered_probes(source), source, item)
            assert any(s == source and words[: len(prefix)] == prefix for s, words in filed), f"no monitor files {item!r}"
    refused = set()
    for source in (entry["canonical_id"] for entry in load_source_registry()):
        for probe in _registered_probes(source):
            row = {"source": source, "acceptance": f"{probe} x", "file": CI_RCA_MONITOR_FILE}
            listed = any(item in probe.split() for item in closes.get(source, []))
            assert (basis_refusal(MONITOR_CLEARED, row, {}) is None) == listed, probe
            refused |= set() if listed else {source}
    assert {"ci_rca", "telemetry_verify", "security_detector_stale", "budget_breach"} <= refused
    for cls in (*BREACH_CLASSES, BLIND):
        row = {"source": "workflow_dispatch_integrity", "acceptance": acceptance_for(cls)}
        assert (basis_refusal(MONITOR_CLEARED, row, {}) is None) == (cls == BLIND), cls


@pytest.mark.parametrize("closes", [None, "--assert-x", ["--assert-y"], [7]])
def test_monitor_cleared_refuses_a_malformed_list(closes: object) -> None:
    entry = {"canonical_id": "s", "acceptance_probes": ["bin/venv-python -m a --assert-x"], "monitor_closes": closes}
    row = {"source": "s", "acceptance": "bin/venv-python -m a --assert-x"}
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=[entry]):
        assert "monitor closes" in (basis_refusal(MONITOR_CLEARED, row, {}) or "")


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


def _builder_names(text: str) -> set[str]:
    """The names a file spells that an attested record can be built from, lower-cased.

    Not reported, all owned by rec-6402: a name assembled at run time, split across string pieces or escaped inside a
    string; a record handed to update_rec from outside the repository; a file git does not track; a verification
    record's own command; and a second builder inside a pinned file that spells only names already pinned for it.
    """
    return {match.group().lower() for match in _BUILDER_NAME.finditer(text)}


def _scanned_files() -> list[str]:
    """Every git-tracked file outside docs/, tests/, audits/ and the verification registry, whose records name tests."""
    registry = f":!{role_rel('verification_registry')}"
    cmd = ["git", "ls-files", "-z", "--", ".", ":!docs", ":!tests", ":!audits", registry]
    listed = subprocess.run(cmd, cwd=_REPO, capture_output=True, check=True)  # noqa: S603, S607 -- literal argv
    return [rel for rel in listed.stdout.decode("utf-8").split("\0") if rel and (_REPO / rel).is_file()]


def test_only_the_cli_builds_an_attested_record() -> None:
    found = {rel: _builder_names((_REPO / rel).read_text(encoding="utf-8", errors="replace")) for rel in _scanned_files()}
    assert {rel: names for rel, names in found.items() if names} == _BUILDERS


def test_builder_scan_covers_every_code_folder() -> None:
    scanned = _scanned_files()
    tops = {rel.split("/", 1)[0] for rel in scanned}
    assert {".claude", ".github", "bin", "packages", "scripts", "src"} <= tops
    assert not {"docs", "tests", "audits"} & tops
    assert not [rel for rel in scanned if rel.startswith(role_rel("verification_registry"))]


@pytest.mark.parametrize(
    "text,names",
    [
        pytest.param('attested_record_for("rec-1", "ok", "satisfied")', {"attested_record_for"}, id="call"),
        pytest.param("from x import attested_record_for as f", {"attested_record_for"}, id="aliased-import"),
        pytest.param("partial(m.attested_record_for, 'rec-1')", {"attested_record_for"}, id="passed-as-a-value"),
        pytest.param('{"attested": v}', {"attested"}, id="dict-display"),
        pytest.param("{'attested': v}", {"attested"}, id="single-quoted"),
        pytest.param("dict(rec_id=r, attested=v, approval_ref=a)", {"approval_ref"}, id="dict-call"),
        pytest.param('record["attested"] = v', {"attested"}, id="subscript"),
        pytest.param('KEY = "approval_ref"', {"approval_ref"}, id="constant-key"),
        pytest.param("dict(zip(sorted(m._ATTESTED_KEYS), v))", {"_attested_keys"}, id="key-set"),
        pytest.param('cli_close_basis("rec-1", "closed")', {"cli_close_basis"}, id="through-the-cli-helper"),
    ],
)
def test_builder_scan_reports_each_spelling(text: str, names: set[str]) -> None:
    assert _builder_names(text) == names


def test_builder_scan_ignores_other_words() -> None:
    assert not _builder_names("the attested image; APPLY_APP_APPROVAL_REFUSED; --closure-approval-ref <ref>")


def test_fingerprint_matches_the_dedup_probe_workflow() -> None:
    workflow = (_REPO / ".github" / "workflows" / "dedup-probe.yml").read_text(encoding="utf-8")
    assert "SYNTHETIC_PROBE_FINGERPRINT" in workflow and "hashlib" not in workflow
