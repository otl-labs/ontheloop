"""Tests for check_source_registry() (widened scan set, PLAN-convergence-health-prod-drift-red)."""

import re
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.ops_governance.check_source_registry import SCANNED_PATHS, _reference_findings, check_source_registry
from scripts.ops_portal.rec_write_guidance import load_source_registry, registry_ids
from scripts.paths import contract_rel, role_rel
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
            "scripts/ci/batch_alarm.py",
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

    @pytest.mark.parametrize(
        "closes, needle",
        [
            (["--assert-x"], None),
            (["--assert-x one"], None),
            (["--assert-x", "--assert-x"], "repeats item '--assert-x'"),
            (["--assert-y"], "0 registered probe(s) carrying '--assert-y'"),
            ([""], "is not a non-empty string"),
            ([7], "is not a non-empty string"),
            ([], "value is not a non-empty list"),
            ("--assert-x", "value is not a non-empty list"),
            (None, "value is not a non-empty list"),
        ],
    )
    def test_monitor_closes_names_a_registered_probe(
        self, fixture_project: Path, capsys, closes: object, needle: str | None
    ) -> None:
        """Every monitor_closes item names one probe of its own entry, once; anything else fails and is named."""

        root = fixture_project
        (root / "config" / "agent" / "data_quality").mkdir(parents=True)
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "ops_data_portal.py").write_text("", encoding="utf-8")
        entry = _mk_entry("doc-freshness") | {
            "acceptance_probes": ["bin/venv-python -m a --assert-x"],
            "monitor_closes": closes,
        }
        (root / "config" / "agent" / "data_quality" / "source_registry.yaml").write_text(
            yaml.dump({"entries": [entry]}), encoding="utf-8"
        )
        failed: list[str] = []
        check_source_registry(failed)
        assert (failed == []) is (needle is None)
        if needle:
            assert "doc-freshness monitor_closes: " in (out := capsys.readouterr().out) and needle in out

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


class TestAgentIdReferences:
    """The registry's entries are well formed and the lists naming agents name live ids (rec-6111)."""

    LIVE = "implement-agent"
    LEGACY = (
        {**_mk_entry("implement-session"), "status": "legacy", "joins_to": "implement-agent"},
        {**_mk_entry("Old Cron"), "status": "legacy"},
    )

    @staticmethod
    def _run(root: Path, capsys, entries: object, files: dict[str, object] | None = None) -> str:
        written = {role_rel("source_registry"): {"entries": entries}, **(files or {})}
        for rel, content in written.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content if isinstance(content, str) else yaml.safe_dump(content), encoding="utf-8")
        failed: list[str] = []
        check_source_registry(failed)
        out = capsys.readouterr().out
        assert bool(failed) == ("FAIL:" in out)
        return out

    def _entries(self, *extra: object) -> list:
        return [_mk_entry(self.LIVE), *self.LEGACY, *extra]

    @pytest.mark.parametrize(
        ("extra", "expected"),
        [
            (_mk_entry("implement-agent"), "'implement-agent' is registered more than once"),
            ({**_mk_entry("x"), "status": "retired"}, "'x' status is 'retired'"),
            ({**_mk_entry("x"), "joins_to": "implement-agent"}, "'x' has joins_to without status legacy"),
            ({**_mk_entry("x"), "status": "legacy", "joins_to": None}, "'x' joins_to None is not a live id"),
            ({**_mk_entry("x"), "status": "legacy", "joins_to": "implement-session"}, "'x' joins_to 'implement-session'"),
            (_mk_entry("Bad Id"), "live id 'Bad Id' is not lower case"),
            ("not-a-mapping", "entries[3] is not a mapping"),
            ({"description": "d"}, "entries[3] has no non-empty string canonical_id"),
            ({"canonical_id": 7}, "entries[3] has no non-empty string canonical_id"),
        ],
    )
    def test_malformed_entry_fails(self, fixture_project: Path, capsys, extra: object, expected: str) -> None:
        out = self._run(fixture_project, capsys, self._entries(extra))
        assert expected in out and "source_registry.yaml" in out

    def test_entries_not_a_list_fails(self, fixture_project: Path, capsys) -> None:
        assert "source_registry.yaml entries is not a list" in self._run(fixture_project, capsys, "nope")

    @pytest.mark.parametrize(
        ("rel", "content", "expected"),
        [
            (
                contract_rel("executor-personas.yaml"),
                {"personas": [{"registry_key": "implement-session"}]},
                "registry_key 'implement-session' is a legacy id; use 'implement-agent'",
            ),
            (role_rel("agents"), {"surfaces": [{"agent": "Old Cron"}]}, "agent 'Old Cron' is a legacy id"),
            (
                contract_rel("ops_recommendations.yaml"),
                {"fields": {"priority": {"derivation": {"source_priority_map": {"ghost": 1}}}}},
                "source_priority_map key 'ghost' is not a registered id",
            ),
        ],
    )
    def test_bad_reference_fails(self, fixture_project: Path, capsys, rel: str, content: dict, expected: str) -> None:
        out = self._run(fixture_project, capsys, self._entries(), {rel: content})
        assert f"{rel} {expected}" in out

    @pytest.mark.parametrize(
        ("rel", "content"),
        [
            (contract_rel("executor-personas.yaml"), "personas: [unclosed"),
            (contract_rel("executor-personas.yaml"), {"personas": {"a": 1}}),
            (role_rel("agents"), {"surfaces": "none"}),
            (role_rel("agents"), {"surfaces": [{"agent": 3}]}),
            (contract_rel("ops_recommendations.yaml"), {"fields": {}}),
        ],
    )
    def test_malformed_referenced_file_fails(self, fixture_project: Path, capsys, rel: str, content: object) -> None:
        out = self._run(fixture_project, capsys, self._entries(), {rel: content})
        assert f"FAIL: {rel} could not be read" in out

    def test_undecodable_referenced_file_fails(self, fixture_project: Path, capsys) -> None:
        rel = contract_rel("executor-personas.yaml")
        (fixture_project / rel).parent.mkdir(parents=True, exist_ok=True)
        (fixture_project / rel).write_bytes(b"\xff\xfe")
        out = self._run(fixture_project, capsys, self._entries())
        assert f"FAIL: {rel} could not be read" in out

    def test_legacy_producer_literal_fails(self, fixture_project: Path, capsys) -> None:
        producer = 'ROW = {"source": "implement-session"}\n'
        out = self._run(fixture_project, capsys, self._entries(), {"scripts/ops_data_portal.py": producer})
        assert "ops_data_portal.py hardcoded source 'implement-session' is a legacy id; use 'implement-agent'" in out

    def test_well_formed_tree_passes_and_absent_files_add_nothing(self, fixture_project: Path, capsys) -> None:
        stored = {"fields": {"priority": {"derivation": {"source_priority_map": {"Old Cron": 3}}}}}
        out = self._run(fixture_project, capsys, self._entries(), {contract_rel("ops_recommendations.yaml"): stored})
        assert "PASS:" in out and "1 agent reference(s) read" in out

    def test_this_repository_passes_and_marks_its_legacy_rows(self, capsys) -> None:
        failed: list[str] = []
        check_source_registry(failed)
        assert failed == [], capsys.readouterr().out

        live, legacy = registry_ids(load_source_registry())
        _, counts = _reference_findings(_common.ROOT, live, legacy)
        for rel in (
            contract_rel("executor-personas.yaml"),
            role_rel("agents"),
            contract_rel("ops_recommendations.yaml"),
        ):
            assert counts[rel] > 0, rel
        assert {
            "agent-cron": None,
            "scoping": None,
            "executor-hotfix": None,
            "implement-session": "implement-agent",
            "Autonomous Postflight Cleanup": "autonomous-postflight-cleanup",
        }.items() <= legacy.items()
