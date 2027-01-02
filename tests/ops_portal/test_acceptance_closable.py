"""The closability rule of acceptance_lint (rec-6320): pure pytest node ids, or a probe registered on the source."""

from __future__ import annotations

import ast
import os
import re
import shlex
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts.ops_portal import acceptance_lint
from scripts.ops_portal.acceptance_lint import (
    is_pure_node_id_command,
    lint_acceptance_command,
    registered_probe,
    registered_probe_error,
)
from scripts.ops_portal.rec_write_guidance import load_source_registry
from scripts.ops_portal.risk_scoring import load_capabilities

ROOT = Path(__file__).resolve().parents[2]
PROBE = "bin/venv-python -m scripts.x.gauge --assert-clear"
NODE = "bin/venv-python -m pytest tests/x.py::test_y -q"


def _registry(**probes: object) -> list[dict]:
    return [
        {"canonical_id": "alpha", "acceptance_probes": [PROBE]},
        {"canonical_id": "manual"},
        {"canonical_id": "beta", "acceptance_probes": ["bin/venv-python -m scripts.y.other --assert-ok"]},
        *({"canonical_id": k, "acceptance_probes": v} for k, v in probes.items()),
    ]


def _lint(cmd: str, source: str) -> bool:
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=_registry()):
        return lint_acceptance_command(cmd, closable_for_source=source)[0]


ADMITTED = [
    (NODE, "manual"),
    ("bin/venv-python -m pytest tests/x.py::test_y tests/x.py::test_z -q", "manual"),
    (f"{PROBE} extra-arg --flag", "alpha"),
    ("pytest tests/x.py::test_y", "manual"),
]
REFUSED = [
    (f"`{NODE}`", "manual"),
    (f"`{PROBE}`", "alpha"),
    ("grep -q foo bar.py", "manual"),
    ("grep -q foo bar.py && grep -q baz bar.py", "manual"),
    (f"! {NODE}", "manual"),
    (f"{NODE} && bin/venv-python -m pytest tests/x.py::test_z -q", "manual"),
    ("bin/venv-python -m pytest tests/x.py -k foo -q", "manual"),
    ("grep -q tests/x.py::y bar.py", "manual"),
    ("grep -q pytest tests/x.py::test_y", "manual"),
    ("echo pytest tests/x.py::test_y", "manual"),
    ("grep -q tests/x.py::test_y pytest.log", "manual"),
    (f"FOO=1 {NODE}", "manual"),
    (PROBE, "beta"),
    (PROBE, "no-such-source"),
    (f"{PROBE} && {PROBE}", "alpha"),
    (f"echo hi && {PROBE}", "alpha"),
]


@pytest.mark.parametrize(("cmd", "source"), ADMITTED)
def test_registered_probe_or_node_ids_only_admits(cmd: str, source: str) -> None:
    assert _lint(cmd, source)


@pytest.mark.parametrize(("cmd", "source"), REFUSED)
def test_registered_probe_or_node_ids_only_refuses(cmd: str, source: str) -> None:
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=_registry()):
        ok, msg = lint_acceptance_command(cmd, closable_for_source=source)
    assert not ok
    assert msg is not None and msg.startswith(f"ERROR: acceptance is not closable for source '{source}'")
    assert "node_id" in msg and "registered" in msg or "backticks" in msg


def test_registered_probe_or_node_ids_only() -> None:
    assert all(_lint(c, s) for c, s in ADMITTED)
    assert not any(_lint(c, s) for c, s in REFUSED)


def test_refusal_names_registered_probes_or_none() -> None:
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=_registry()):
        assert PROBE in (lint_acceptance_command("grep -q a b", closable_for_source="alpha")[1] or "")
        assert "none registered" in (lint_acceptance_command("grep -q a b", closable_for_source="manual")[1] or "")


def test_empty_acceptance_keeps_its_verdict() -> None:
    assert _lint("", "alpha")
    assert _lint("   ", "alpha")


@pytest.mark.parametrize(
    "bad",
    ["bin/venv-python -m a --assert-x && bin/venv-python -m b --assert-y", "bin/venv-python -m a --check", 7, {"a": 1}, ""],
)
def test_malformed_registered_probe_never_admits(bad: object) -> None:
    registry = [{"canonical_id": "gamma", "acceptance_probes": [bad]}]
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=registry):
        cmd = bad if isinstance(bad, str) and bad else "bin/venv-python -m a --check"
        assert not lint_acceptance_command(cmd, closable_for_source="gamma")[0]


@pytest.mark.parametrize("value", ["not-a-list", None])
def test_malformed_probe_list_is_ignored(value: object) -> None:
    registry = [{"canonical_id": "gamma", "acceptance_probes": value}]
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=registry):
        assert not lint_acceptance_command(PROBE, closable_for_source="gamma")[0]


@pytest.mark.parametrize(("probe", "ok"), [(PROBE, True), (7, False), ({}, False), ("", False), ("a --x", False)])
def test_registered_probe_error(probe: object, ok: bool) -> None:
    assert (registered_probe_error(probe) is None) is ok


def test_closable_omitted_leaves_existing_verdicts_intact() -> None:
    assert lint_acceptance_command("grep -q foo bar.py") == (True, None)
    assert lint_acceptance_command(NODE) == (True, None)
    assert lint_acceptance_command("! grep -q foo bar.py") == (True, None)
    assert lint_acceptance_command("grep -q foo bar.py", require_discrimination=True)[0] is False


def test_pure_node_id_command_rejects_unparseable() -> None:
    assert not is_pure_node_id_command("pytest tests/x.py::y '")
    assert not is_pure_node_id_command("")


def test_a_leading_comment_line_is_not_a_pure_node_id_command() -> None:
    assert not is_pure_node_id_command("# why\npytest tests/x.py::y")


def test_python_interpreter_forms_are_command_position() -> None:
    assert is_pure_node_id_command("python3 -m pytest tests/x.py::y")
    assert not is_pure_node_id_command("python3 script.py pytest tests/x.py::y")


def test_closable_rule_test_keeps_the_lint_leash() -> None:
    assert "tests/ops_portal/test_acceptance_closable.py" in load_capabilities()["boundary_patterns"]


def _lazy(module: str, attr: str):
    return lambda: getattr(__import__(module, fromlist=["x"]), attr)


def _tf_acceptance() -> str:
    import importlib

    tf_escalate = importlib.import_module("scripts.convergence_health.escalate")
    from scripts.convergence_health.assess import HealthVerdict

    verdict = HealthVerdict(status="red", red_age_hours=9.0, unapplied_backlog=0, severity="high")
    return tf_escalate._build_rec_fields(verdict, "persistently_red")["acceptance"]


def _drift_acceptance(builder: str) -> str:
    from scripts.convergence_health import code_drift

    return getattr(code_drift, builder)(["fn-a", "fn-b"], "c" * 40)["acceptance"]


def _backlog_acceptance(source: str) -> str:
    from scripts.backlog_health import escalate as bh_escalate

    return bh_escalate._acceptance_for(source)


SELF_CLOSING_SITES = [
    ("tf_convergence_stale", "--assert-converged", _tf_acceptance),
    ("ducklake_code_drift", "--assert-no-drift", lambda: _drift_acceptance("_build_ducklake_drift_rec_fields")),
    (
        "live_column_drift",
        "--assert-columns-match",
        lambda: __import__("scripts.convergence_health.column_drift", fromlist=["x"])._build_fields(("x",))["acceptance"],
    ),
    ("prod_code_drift", "--assert-no-drift", lambda: _drift_acceptance("_build_prod_drift_rec_fields")),
    (
        "decision_census",
        "--assert-merge-acknowledged",
        lambda: __import__("scripts.checks.decisions.append_only_census_recs", fromlist=["x"]).acceptance_for("a" * 40),
    ),
    *(
        (source, "--assert-clear", lambda source=source: _backlog_acceptance(source))
        for source in (
            "backlog_health_vacuous_probe",
            "backlog_health_acceptance_quality",
            "backlog_health_dependency_ref",
            "backlog_health_premise_dead",
        )
    ),
]


def _cost_acceptance() -> str:
    from scripts.cost_reconciliation import TriggerResult, build_rec_fields

    trigger = TriggerResult(key="s3_share_of_bill", label="S3 share", tripped=True, measured=60.0, threshold=50.0, unit="%")
    return build_rec_fields(trigger, "2026-06")["acceptance"]


C1_SITES = [
    (
        "telemetry_verify",
        "--assert-class-zero",
        lambda: __import__("scripts.telemetry_capture.verify", fromlist=["x"]).acceptance_for("column_mismatch"),
    ),
    (
        "telemetry_verify",
        "--assert-pass",
        lambda: __import__("scripts.ducklake_smoke.lambda_telemetry_causal_chain", fromlist=["x"]).acceptance_for(
            "causal_chain_persist_loss"
        ),
    ),
    (
        "telemetry_verify",
        "--assert-pass",
        lambda: __import__("scripts.ducklake_smoke.lambda_telemetry_causal_chain", fromlist=["x"]).acceptance_for(
            "causal_chain_post_persist_loss"
        ),
    ),
    (
        "telemetry_verify",
        "--assert-zero-mismatches",
        lambda: __import__("scripts.ducklake_smoke.lambda_telemetry_golden_gates", fromlist=["x"]).acceptance(),
    ),
    (
        "security_detector_stale",
        "--assert-healthy",
        lambda: __import__("scripts.ci.security_detector_probe", fromlist=["x"]).build_rec_fields(["x"])["acceptance"],
    ),
    ("cost_reconciliation", "--assert-clear", _cost_acceptance),
]


def _captured_acceptance(call) -> str:
    """The acceptance of the one rec the filer really writes (file_rec patched, CI unset)."""
    with patch.dict(os.environ, {}, clear=False), patch("scripts.ops_data_portal.file_rec", return_value="rec-1") as filed:
        os.environ.pop("CI", None)
        call()
    assert filed.called
    return filed.call_args.args[0]["acceptance"]


def _breach_local() -> str:
    from scripts.checks import _budget_recs

    with patch.object(_budget_recs, "find_recs", return_value=[]):
        return _captured_acceptance(lambda: _budget_recs._file_budget_breach_rec(400.0, ["a.py"], "pytest"))


def _bypass_local() -> str:
    from scripts.checks import _budget_recs

    return _captured_acceptance(lambda: _budget_recs._file_budget_bypass_rec(400.0, ["a.py"], "why"))


def _breach_ingest() -> str:
    from scripts.convergence_health import budget_ingest

    group = {"branch": "b", "dominant_phase": "pytest", "worst": {"elapsed_s": 400.0}}
    with (
        patch.object(budget_ingest, "_build_ingest_context", return_value="ctx"),
        patch.object(budget_ingest, "_outcome_label", return_value="breach"),
    ):
        return budget_ingest._build_ingest_rec_fields(group)["acceptance"]


def _warn_audit() -> str:
    from scripts.ops_portal import ci_rca_runtime

    row = {"id": "rec-9", "source": "ci_rca", "created_timestamp": "2099-01-01", "context_v2_json": "{}x"}
    return _captured_acceptance(
        lambda: ci_rca_runtime.back_validate_ci_rca(cache_rows=[row], since="2000-01-01", refile_audit=True)
    )


def _fallback_placeholder() -> str:
    from scripts.ci_rca import fallback

    return fallback._acceptance(None, ".github/workflows/ci.yml")


C2_SITES = [
    ("budget_breach", "--assert-breach-quiet", _breach_local),
    ("budget_breach", "--assert-breach-quiet", _breach_ingest),
    ("budget_bypass", "--assert-bypass-quiet", _bypass_local),
    ("ci_rca_warn_period_audit", "--assert-conformant", _warn_audit),
    ("ci_rca", "--assert-workflow-green", _fallback_placeholder),
]


CONFORMING_SITES = [
    ("code-smell", lambda: __import__("scripts.checks.hygiene.derived_list_recs", fromlist=["x"]).acceptance_for("a/b.py")),
    (
        "decision_census",
        lambda: __import__("scripts.checks.decisions.append_only_census_recs", fromlist=["x"])._ledger_acceptance(),
    ),
    ("reversal_review", lambda: __import__("scripts.preflight.reversal_reviews", fromlist=["x"]).acceptance_for(5)),
    ("actions_capacity", lambda: __import__("scripts.ci.actions_capacity_alarm", fromlist=["x"]).acceptance_for("cls")),
    ("telemetry_verify", lambda: __import__("scripts.ci.telemetry_alarm_recs", fromlist=["x"]).acceptance_for("alarm")),
    *(
        (
            "full_tier_batch_alarm",
            lambda cls=cls: __import__("scripts.ci.batch_alarm", fromlist=["x"]).acceptance_for(cls, "a" * 40),
        )
        for cls in ("batch_aborted", "last_green_stale")
    ),
    ("ci_rca", lambda: _dedup_acceptance()),
    (
        "ci_rca_probe_health",
        lambda: __import__("scripts.ci_rca.probe_health", fromlist=["x"])._build_rec_fields(1, 2, 0.5, 7)["acceptance"],
    ),
    ("feedback_loop", lambda: _feedback_acceptance()),
    ("manual", lambda: __import__("scripts.ops.drain_glue_orphan._phases", fromlist=["x"])._REMOVAL_REC_ACCEPTANCE),
    ("telemetry_verify", lambda: __import__("scripts.telemetry_verify.__main__", fromlist=["x"]).acceptance_for("cls")),
    ("telemetry_verify", lambda: __import__("scripts.telemetry_verify.__main__", fromlist=["x"]).owners_acceptance()),
    (
        "loop_liveness_stale",
        lambda: __import__("scripts.convergence_health.sensor_liveness", fromlist=["x"])._probe_acceptance("a.yml", "success"),
    ),
    (
        "workflow_dispatch_integrity",
        lambda: __import__("scripts.convergence_health.dispatch_integrity", fromlist=["x"]).acceptance_for("oidc_subject"),
    ),
    ("tf_drift", lambda: f"{registered_probe('tf_drift', '--assert-record')} green"),
    ("reconcile_starved", lambda: f"{registered_probe('reconcile_starved', '--assert-record')} green"),
    ("manual", lambda: __import__("scripts.ducklake_smoke.lambda_ops_gates", fromlist=["x"]).READ_YOUR_WRITE_ACCEPTANCE),
    ("manual", lambda: __import__("scripts.ducklake_smoke.lambda_ops_gates", fromlist=["x"]).ROW_RULES_ACCEPTANCE),
    ("manual", lambda: __import__("scripts.ops_portal.maintenance_ops", fromlist=["x"]).SELFTEST_ROUNDTRIP_ACCEPTANCE),
    *[(source, sample) for source, _token, sample in SELF_CLOSING_SITES],
    *[(source, sample) for source, _token, sample in C1_SITES],
    *[(source, sample) for source, _token, sample in C2_SITES],
]


def _dedup_acceptance() -> str:
    from scripts.preflight import ci_rca_gauges

    with patch.object(ci_rca_gauges, "_build_dedup_effectiveness_context", return_value="ctx"):
        return ci_rca_gauges._build_dedup_effectiveness_fields({})["acceptance"]


def _feedback_acceptance() -> str:
    from scripts.feedback_loop import proposals

    return proposals._command(SimpleNamespace(detector_id="d1", subject_key="s k"), 3)


@pytest.mark.parametrize(("source", "sample"), CONFORMING_SITES, ids=[f"{s}-{i}" for i, (s, _) in enumerate(CONFORMING_SITES)])
def test_machine_filer_templates_are_closable(source: str, sample) -> None:
    assert source in {e["canonical_id"] for e in load_source_registry()}
    ok, msg = lint_acceptance_command(sample(), closable_for_source=source)
    assert ok, msg


@pytest.mark.parametrize(
    ("source", "token", "sample"), SELF_CLOSING_SITES, ids=[f"{s}-{i}" for i, (s, _t, _f) in enumerate(SELF_CLOSING_SITES)]
)
def test_self_closing_sensor_templates_are_closable(source: str, token: str, sample) -> None:
    text = sample()
    ok, msg = lint_acceptance_command(text, closable_for_source=source)
    assert ok, msg
    assert text.startswith(registered_probe(source, token))


@pytest.mark.parametrize(("source", "token", "sample"), C1_SITES, ids=[f"{s}-{i}" for i, (s, _t, _f) in enumerate(C1_SITES)])
def test_telemetry_security_and_cost_templates_are_closable(source: str, token: str, sample) -> None:
    text = sample()
    ok, msg = lint_acceptance_command(text, closable_for_source=source)
    assert ok, msg
    assert text.startswith(registered_probe(source, token))


@pytest.mark.parametrize(("source", "token", "sample"), C2_SITES, ids=[f"{s}-{i}" for i, (s, _t, _f) in enumerate(C2_SITES)])
def test_budget_audit_and_fallback_templates_are_closable(source: str, token: str, sample) -> None:
    text = sample()
    ok, msg = lint_acceptance_command(text, closable_for_source=source)
    assert ok, msg
    assert text.startswith(registered_probe(source, token))


def test_no_machine_filer_is_pending() -> None:
    """Every probe source has a filer row, and every probe module declares its token."""
    covered = {source for source, _sample in CONFORMING_SITES}
    assert {e["canonical_id"] for e in load_source_registry() if e.get("acceptance_probes")} <= covered
    for source, module, token in _probe_keys():
        path = ROOT.joinpath(*module.split("."))
        target = path / "__main__.py" if path.is_dir() else path.with_suffix(".py")
        assert token in target.read_text(encoding="utf-8"), f"{source}: {module} does not declare {token}"
    assert "PENDING" + "_FILERS" not in globals()


def test_registered_probe_selects_by_assert_token() -> None:
    other = "bin/venv-python -m scripts.y.other --assert-ok"
    registry = [
        {"canonical_id": "alpha", "acceptance_probes": [PROBE, other]},
        {"canonical_id": "dup", "acceptance_probes": [PROBE, PROBE]},
        {"canonical_id": "bad", "acceptance_probes": ["bin/venv-python -m a --check", 7]},
        {"canonical_id": "manual"},
    ]
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=registry):
        assert registered_probe("alpha", "--assert-clear") == PROBE
        assert registered_probe("alpha", "--assert-ok") == other
        for source, token in (
            ("alpha", "--assert-none"),
            ("dup", "--assert-clear"),
            ("bad", "--check"),
            ("manual", "--assert-clear"),
            ("ghost", "--assert-clear"),
        ):
            with pytest.raises(ValueError, match=rf"{source}.*{token}.*\b[01]\b|{source}.*{token}.*2"):
                registered_probe(source, token)


def _constants(tree: ast.AST) -> list[str]:
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            out.append("".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            out.append(node.value)
    return out


def _probe_keys() -> list[tuple[str, str, str]]:
    keys = []
    for entry in load_source_registry():
        for probe in entry.get("acceptance_probes") or []:
            if registered_probe_error(probe) is not None:
                continue
            tokens = shlex.split(probe)
            module = tokens[tokens.index("-m") + 1]
            keys.extend((entry["canonical_id"], module, t) for t in acceptance_lint.probe_assert_tokens(probe))
    return keys


def test_no_filer_restates_a_registered_probe() -> None:
    sentinel = []
    for entry in load_source_registry():
        entry = dict(entry)
        if entry.get("acceptance_probes"):
            entry["acceptance_probes"] = [
                p.replace("bin/venv-python", "bin/sentinel-python", 1) for p in entry["acceptance_probes"]
            ]
        sentinel.append(entry)
    with patch("scripts.ops_portal.rec_write_guidance.load_source_registry", return_value=sentinel):
        for source, sample in CONFORMING_SITES:
            probes = next(e.get("acceptance_probes") for e in sentinel if e["canonical_id"] == source)
            if probes:
                text = sample()
                assert any(text.startswith(p) for p in probes), f"{source}: {text!r} does not start from the registry"

    keys = _probe_keys()
    hits = []
    for path in sorted((ROOT / "scripts").rglob("*.py")):
        for const in _constants(ast.parse(path.read_text(encoding="utf-8"))):
            words = const.split()
            for source, module, token in keys:
                if re.search(rf"-m {re.escape(module)}(\s|$)", const) and token in words:
                    hits.append(f"{path.relative_to(ROOT)}: restates {source} probe {module} {token}")
    assert not hits, hits
