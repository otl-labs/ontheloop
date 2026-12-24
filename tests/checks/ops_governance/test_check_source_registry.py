"""Tests for check_source_registry() (widened scan set, PLAN-convergence-health-prod-drift-red)."""

import re
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts.checks.ops_governance.check_source_registry import SCANNED_PATHS, check_source_registry
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401


def _mk_entry(cid: str) -> dict:
    return {"canonical_id": cid, "description": "d", "signal_interpretation": "s", "added_date": "2026-01-01"}


def _raw_probe_count(text: str) -> int:
    """Quoted entries under every acceptance_probes key, counted from the raw text (flow or block style)."""
    lines, total = text.split("\n"), 0
    for n, line in enumerate(lines):
        key = re.match(r"\s+acceptance_probes:(.*)$", line)
        if not key:
            continue
        chunks = [key.group(1)]
        for follow in lines[n + 1 :]:
            if not re.match(r"\s+- [\"']", follow):
                break
            chunks.append(follow)
        total += sum(len(re.findall(r"\"[^\"]*\"|'[^']*'", c)) for c in chunks)
    return total


class TestScannedPaths:
    """SCANNED_PATHS (the complete scan set) includes the portal surface and every enumerated
    producer module (constraints: exactly this list, never scripts/** wholesale)."""

    def test_scanned_paths_includes_portal_and_producer_modules(self) -> None:
        required = {
            "scripts/ops_data_portal.py",
            "scripts/ops_portal/*.py",
            "scripts/convergence_health/code_drift.py",
            "scripts/convergence_health/escalate.py",
            "scripts/convergence_health/sensor_liveness.py",
            "scripts/checks/_budget_recs.py",
            "scripts/ci_rca/probe_health.py",
            "scripts/preflight/ci_rca_gauges.py",
            "scripts/ducklake_smoke/lambda_ops_gates.py",
            "scripts/backlog_health/escalate.py",
            "scripts/checks/decisions/append_only_census_recs.py",
            "scripts/telemetry_verify/alarms.py",
            "scripts/ci/actions_capacity_alarm.py",
            "scripts/convergence_health/dispatch_integrity.py",
            "scripts/preflight/reversal_reviews.py",
            "scripts/feedback_loop/proposals.py",
            "scripts/checks/hygiene/derived_list_recs.py",
        }
        assert required <= set(SCANNED_PATHS)


class TestCheckSourceRegistry:
    """Tests for check_source_registry()."""

    def test_source_registry_ci_guard_accepts_registered(self, tmp_path: Path) -> None:
        """check_source_registry() passes when the portal surface hardcodes only registered sources."""

        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        (tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("doc-freshness"), _mk_entry("orphan-code")]}),
            encoding="utf-8",
        )
        (tmp_path / "scripts").mkdir(parents=True)
        (tmp_path / "scripts" / "ops_data_portal.py").write_text(
            'ROW = {"source": "doc-freshness"}\nOTHER = {"source": "orphan-code"}\n', encoding="utf-8"
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            check_source_registry(failed)
        assert failed == [], f"Expected no failures but got: {failed}"

    def test_source_registry_ci_guard_rejects_unregistered(self, tmp_path: Path) -> None:
        """check_source_registry() fails when the portal surface hardcodes an unregistered source."""

        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        (tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("doc-freshness")]}),
            encoding="utf-8",
        )
        (tmp_path / "scripts").mkdir(parents=True)
        (tmp_path / "scripts" / "ops_data_portal.py").write_text(
            'ROW = {"source": "unregistered-agent-xyz"}\n', encoding="utf-8"
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            check_source_registry(failed)
        assert "Source registry CI guard" in failed

    def test_malformed_acceptance_probe_fails(self, fixture_project: Path, capsys) -> None:
        """A no---assert probe, a two-segment probe, a non-str and an empty probe, and a null or non-list value each
        fail the check and are named."""

        root = fixture_project
        (root / "config" / "agent" / "data_quality").mkdir(parents=True)
        entry = _mk_entry("doc-freshness") | {
            "acceptance_probes": ["bin/venv-python -m a --check", "x --assert-a && y --assert-b", 7, ""]
        }
        entries = [
            entry,
            _mk_entry("orphan-code") | {"acceptance_probes": "not-a-list"},
            _mk_entry("brainstorm") | {"acceptance_probes": None},
        ]
        (root / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": entries}), encoding="utf-8"
        )
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")

        failed: list[str] = []
        check_source_registry(failed)
        out = capsys.readouterr().out
        assert "Source registry CI guard" in failed
        for needle in ("acceptance_probes[0]", "acceptance_probes[1]", "acceptance_probes[2]", "acceptance_probes[3]"):
            assert needle in out
        assert "orphan-code acceptance_probes[-]" in out
        assert "brainstorm acceptance_probes[-]" in out

    def test_real_registry_acceptance_probes_are_well_formed(self, capsys) -> None:
        """The repository registry passes the probe shape check and counts every registered probe."""

        failed: list[str] = []
        check_source_registry(failed)
        assert failed == []
        checked = int(re.search(r"(\d+) acceptance probe\(s\) checked", capsys.readouterr().out).group(1))  # type: ignore[union-attr]
        raw = Path(__file__).resolve().parents[3] / "config" / "agent" / "data_quality" / "source_registry.yaml"
        assert checked == _raw_probe_count(raw.read_text(encoding="utf-8"))
        assert checked >= 28

    def test_repeated_assert_token_on_one_source_fails(self, fixture_project: Path, capsys) -> None:
        """Two probes on one entry sharing an --assert token fail; two distinct tokens pass."""

        root = fixture_project
        (root / "config" / "agent" / "data_quality").mkdir(parents=True)
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")
        registry = root / "config" / "agent" / "data_quality" / "source_registry.yaml"
        for probes, ok in (
            (["bin/venv-python -m a --assert-x", "bin/venv-python -m b --assert-x"], False),
            (["bin/venv-python -m a --assert-x", "bin/venv-python -m b --assert-y"], True),
        ):
            registry.write_text(
                yaml.dump({"entries": [_mk_entry("doc-freshness") | {"acceptance_probes": probes}]}), encoding="utf-8"
            )
            failed: list[str] = []
            check_source_registry(failed)
            out = capsys.readouterr().out
            assert (failed == []) is ok
            if not ok:
                assert "doc-freshness" in out and "--assert-x" in out

    def test_schedule_yaml_is_not_read(self, fixture_project: Path) -> None:
        """A schedule.yaml naming an unregistered agent is ignored: the schedule leg is retired (Decision 302)."""

        root = fixture_project
        (root / "config" / "agent" / "data_quality").mkdir(parents=True)
        (root / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("doc-freshness")]}),
            encoding="utf-8",
        )
        (root / ".github" / "agents").mkdir(parents=True)
        (root / ".github" / "agents" / "schedule.yaml").write_text(
            yaml.dump({"agents": [{"name": "doc-freshness"}, {"name": "unregistered-agent-xyz"}]}),
            encoding="utf-8",
        )
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")

        failed: list[str] = []
        check_source_registry(failed)
        assert failed == [], f"Expected no failures but got: {failed}"

    def test_rejects_unregistered_literal_in_producer_module(self, tmp_path: Path) -> None:
        """check_source_registry() fails when a SCANNED_PATHS producer module (not the portal
        surface) hardcodes an unregistered source literal -- the widened-scan defect this plan
        closes (Defect C: the old guard scanned only schedule.yaml and the portal files)."""

        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        (tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("ducklake_code_drift")]}),
            encoding="utf-8",
        )
        (tmp_path / "scripts" / "ops_data_portal.py").parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")
        (tmp_path / "scripts" / "convergence_health").mkdir(parents=True)
        (tmp_path / "scripts" / "convergence_health" / "code_drift.py").write_text(
            'FIELDS = {"source": "not-a-registered-source"}\n',
            encoding="utf-8",
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            check_source_registry(failed)
        assert "Source registry CI guard" in failed

    def test_producer_module_with_registered_literal_passes(self, tmp_path: Path) -> None:
        """The mirror-image positive case: a producer module hardcoding an ALREADY-registered
        source literal does not fail the widened scan."""

        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        (tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("ducklake_code_drift")]}),
            encoding="utf-8",
        )
        (tmp_path / "scripts" / "ops_data_portal.py").parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")
        (tmp_path / "scripts" / "convergence_health").mkdir(parents=True)
        (tmp_path / "scripts" / "convergence_health" / "code_drift.py").write_text(
            'FIELDS = {"source": "ducklake_code_drift"}\n',
            encoding="utf-8",
        )

        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            check_source_registry(failed)
        assert failed == [], f"Expected no failures but got: {failed}"

    def test_real_feedback_loop_proposals_literal_is_seen_by_the_guard(self, tmp_path: Path) -> None:
        """The guard really sees proposals.py's source literal: unregistered fails naming it, registered passes."""

        real = Path(__file__).resolve().parents[3] / "scripts" / "feedback_loop" / "proposals.py"
        (tmp_path / "scripts" / "feedback_loop").mkdir(parents=True)
        (tmp_path / "scripts" / "feedback_loop" / "proposals.py").write_text(
            real.read_text(encoding="utf-8"), encoding="utf-8"
        )
        (tmp_path / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")
        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        registry = tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml"

        registry.write_text(yaml.dump({"entries": [_mk_entry("manual")]}), encoding="utf-8")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed: list[str] = []
            check_source_registry(failed)
        assert "Source registry CI guard" in failed

        registry.write_text(yaml.dump({"entries": [_mk_entry("manual"), _mk_entry("feedback_loop")]}), encoding="utf-8")
        with patch("scripts.checks._common.ROOT", tmp_path):
            failed = []
            check_source_registry(failed)
        assert failed == [], failed

    def test_real_repo_backlog_health_literals_are_registered(self) -> None:
        """Integration check against the real repo (no tmp_path fixture): the four
        backlog_health source literals escalate.py writes are all registered in
        config/agent/data_quality/source_registry.yaml, so the widened scan set passes clean."""
        failed: list[str] = []
        check_source_registry(failed)
        assert failed == [], f"Expected no failures but got: {failed}"

    def test_declares_examined_outcome(self, tmp_path: Path) -> None:
        """Decision 170: the check declares examined() so it can shed its
        config/check_accounting_baseline.yaml grandfather entry."""

        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        (tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("manual")]}),
            encoding="utf-8",
        )
        (tmp_path / "scripts").mkdir(parents=True)
        (tmp_path / "scripts" / "ops_data_portal.py").write_text('X = {"source": "manual"}\n', encoding="utf-8")

        with (
            patch("scripts.checks._common.ROOT", tmp_path),
            patch("scripts.checks.ops_governance.check_source_registry.registry.examined") as mock_examined,
        ):
            failed: list[str] = []
            check_source_registry(failed)
        mock_examined.assert_called_once()
        assert mock_examined.call_args.args[0] == 1  # the one "manual" literal in ops_data_portal.py
        assert mock_examined.call_args.kwargs.get("unit") == "source_literals"

    def test_missing_source_registry_yaml_fails_and_declares_skipped(self, tmp_path: Path) -> None:
        """A missing source_registry.yaml is a precondition failure (not zero literals found) --
        declares skipped(), not examined(), and fails before any scan is attempted."""

        with (
            patch("scripts.checks._common.ROOT", tmp_path),
            patch("scripts.checks.ops_governance.check_source_registry.registry.skipped") as mock_skipped,
            patch("scripts.checks.ops_governance.check_source_registry.registry.examined") as mock_examined,
        ):
            failed: list[str] = []
            check_source_registry(failed)
        assert "Source registry CI guard" in failed
        mock_skipped.assert_called_once()
        mock_examined.assert_not_called()

    def test_placeholder_source_literal_is_skipped_not_counted(self, tmp_path: Path) -> None:
        """A matched literal that starts with '{' (a template/format placeholder, never a real
        registered value) is skipped rather than flagged as an unregistered violation or counted
        toward examined()."""

        (tmp_path / "config" / "agent" / "data_quality").mkdir(parents=True)
        (tmp_path / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [_mk_entry("manual")]}),
            encoding="utf-8",
        )
        (tmp_path / "scripts" / "ops_data_portal.py").parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "scripts" / "ops_data_portal.py").write_text(
            'X = {"source": "{dynamic_source}", "source": "manual"}\n', encoding="utf-8"
        )

        with (
            patch("scripts.checks._common.ROOT", tmp_path),
            patch("scripts.checks.ops_governance.check_source_registry.registry.examined") as mock_examined,
        ):
            failed: list[str] = []
            check_source_registry(failed)
        assert failed == [], f"Expected no failures but got: {failed}"
        # Only the "manual" literal counts -- the "{dynamic_source}" placeholder is skipped.
        assert mock_examined.call_args.args[0] == 1
