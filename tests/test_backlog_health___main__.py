"""Mirror test for scripts/backlog_health/__main__.py (PLAN-backlog-health-detection)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from scripts.backlog_health import __main__ as cli
from scripts.backlog_health import census as census_mod
from scripts.backlog_health import escalate as escalate_mod
from scripts.backlog_health import probe as probe_mod
from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused


class TestBuildParser:
    def test_three_subcommands_wired(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(["census"])
        assert args.command == "census"
        assert args.handler is cli.cmd_census

        args = parser.parse_args(["probe"])
        assert args.handler is cli.cmd_probe

        args = parser.parse_args(["escalate"])
        assert args.handler is cli.cmd_escalate

    def test_dry_run_flag_defaults_false(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(["census"])
        assert args.dry_run is False

    def test_dry_run_flag_settable(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(["escalate", "--dry-run"])
        assert args.dry_run is True

    def test_requires_a_subcommand(self) -> None:
        parser = cli.build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args([])

    def test_accepts_the_exact_production_invocation_order(self, tmp_path: Path) -> None:
        # Regression (code review): the workflow invokes `<subcommand> --artifact-dir PATH`,
        # subcommand FIRST -- a flag registered only on the top-level parser silently rejects
        # this exact order with SystemExit(2), which no other test caught because they all
        # placed --artifact-dir before the subcommand.
        parser = cli.build_parser()
        for argv in (
            ["census", "--artifact-dir", str(tmp_path)],
            ["probe", "--artifact-dir", str(tmp_path)],
            ["escalate", "--artifact-dir", str(tmp_path), "--dry-run"],
        ):
            args = parser.parse_args(argv)
            assert args.artifact_dir == tmp_path


class TestCmdCensus:
    def test_writes_artifact_and_writes_nothing_upstream(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_result = {"counts": {"probeable": 1}, "buckets": {}, "probe_payload": [], "recent_commits": [], "open_rows": []}
        monkeypatch.setattr(census_mod, "run_census", lambda **kwargs: fake_result)
        parser = cli.build_parser()
        args = parser.parse_args(["census", "--artifact-dir", str(tmp_path)])
        exit_code = cli.cmd_census(args)
        assert exit_code == 0
        written = json.loads((tmp_path / cli._CENSUS_ARTIFACT).read_text())
        assert written == {"probe_payload": fake_result["probe_payload"]}

    def test_hands_the_probe_stage_only_the_fields_it_reads(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        row = {
            "id": "rec-1",
            "status": "open",
            "file": "scripts/some_file.py",
            "title": "a title",
            "context": "a context",
            "acceptance": "grep -q foo a.py",
        }
        prose = {"id": "rec-2", "status": "open", "title": "a second title", "acceptance": "Manual review by hand"}
        monkeypatch.setattr(census_mod, "read_open_recs", lambda **kwargs: [row, prose])
        args = cli.build_parser().parse_args(["census", "--artifact-dir", str(tmp_path)])
        assert cli.cmd_census(args) == 0
        assert [path.name for path in tmp_path.iterdir()] == [cli._CENSUS_ARTIFACT]
        digest = hashlib.sha256(b"grep -q foo a.py").hexdigest()
        assert json.loads((tmp_path / cli._CENSUS_ARTIFACT).read_text()) == {
            "probe_payload": [{"id": "rec-1", "acceptance": "grep -q foo a.py", "acceptance_sha256": digest}]
        }

    def test_dry_run_still_writes_local_handoff_artifact(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_result: dict[str, object] = {
            "counts": {},
            "buckets": {},
            "probe_payload": [],
            "recent_commits": [],
            "open_rows": [],
        }
        monkeypatch.setattr(census_mod, "run_census", lambda **kwargs: fake_result)
        parser = cli.build_parser()
        args = parser.parse_args(["census", "--artifact-dir", str(tmp_path), "--dry-run"])
        cli.cmd_census(args)
        assert (tmp_path / cli._CENSUS_ARTIFACT).is_file()


class TestCmdProbe:
    def test_reads_census_writes_probe_artifact(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        census_result = {"probe_payload": [{"id": "rec-1", "acceptance": "echo hi", "acceptance_sha256": "h"}]}
        (tmp_path / cli._CENSUS_ARTIFACT).write_text(json.dumps(census_result))
        monkeypatch.setattr(cli, "_current_main_sha", lambda repo_root: "deadbeef")
        fake_probe_result = {"main_sha": "deadbeef", "isolation_available": True, "verdicts": {"rec-1": probe_mod.PASS}}
        monkeypatch.setattr(probe_mod, "run_all", lambda payload, **kwargs: fake_probe_result)
        parser = cli.build_parser()
        args = parser.parse_args(["probe", "--artifact-dir", str(tmp_path)])
        exit_code = cli.cmd_probe(args)
        assert exit_code == 0
        written = json.loads((tmp_path / cli._PROBE_ARTIFACT).read_text())
        assert written == fake_probe_result

    def test_isolation_unavailable_with_pending_work_is_nonzero_exit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        census_result = {"probe_payload": [{"id": "rec-1", "acceptance": "echo hi", "acceptance_sha256": "h"}]}
        (tmp_path / cli._CENSUS_ARTIFACT).write_text(json.dumps(census_result))
        monkeypatch.setattr(cli, "_current_main_sha", lambda repo_root: "deadbeef")
        fake_probe_result = {
            "main_sha": "deadbeef",
            "isolation_available": False,
            "verdicts": {"rec-1": probe_mod.ISOLATION_UNAVAILABLE},
        }
        monkeypatch.setattr(probe_mod, "run_all", lambda payload, **kwargs: fake_probe_result)
        parser = cli.build_parser()
        args = parser.parse_args(["probe", "--artifact-dir", str(tmp_path)])
        assert cli.cmd_probe(args) == 1

    def test_missing_census_artifact_raises(self, tmp_path: Path) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(["probe", "--artifact-dir", str(tmp_path)])
        with pytest.raises(RuntimeError, match="expected artifact not found"):
            cli.cmd_probe(args)


class TestCmdEscalate:
    def test_wires_rejoin_classify_and_episodes(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        handoff = {"probe_payload": [{"id": "rec-1", "acceptance": "x", "acceptance_sha256": "h"}]}
        (tmp_path / cli._CENSUS_ARTIFACT).write_text(json.dumps(handoff))
        (tmp_path / cli._PROBE_ARTIFACT).write_text(json.dumps({"main_sha": "x", "isolation_available": True, "verdicts": {}}))
        monkeypatch.setattr(census_mod, "read_open_recs", lambda **kwargs: [{"id": "rec-1", "status": "open"}])
        monkeypatch.setattr(census_mod, "collect_recent_commits", lambda **kwargs: [])
        fake_results = {source: {"action": "none", "rec_id": None, "count": 0} for source in escalate_mod.ALL_SOURCES}
        run_all_episodes_mock = MagicMock(return_value=fake_results)
        monkeypatch.setattr(escalate_mod, "run_all_episodes", run_all_episodes_mock)
        parser = cli.build_parser()
        args = parser.parse_args(["escalate", "--artifact-dir", str(tmp_path), "--dry-run"])
        exit_code = cli.cmd_escalate(args)
        assert exit_code == 0
        run_all_episodes_mock.assert_called_once()
        assert run_all_episodes_mock.call_args.kwargs["dry_run"] is True

    def test_three_stages_find_every_class_from_escalates_own_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        created = "2026-10-01T00:00:00Z"
        rows = [
            {
                "id": "rec-1",
                "status": "open",
                "file": "CLAUDE.md",
                "acceptance": "grep -q On AGENTS.md",
                "title": "passes already",
            },
            {
                "id": "rec-2",
                "status": "open",
                "file": "AGENTS.md",
                "acceptance": "",
                "title": "waits",
                "dependencies": ["rec-9"],
            },
            {"id": "rec-3", "status": "open", "file": "scripts/not_there.py", "acceptance": "", "title": "target is gone"},
            {
                "id": "rec-4",
                "status": "open",
                "file": "docs/PROJECT_CONTEXT.md",
                "acceptance": "bin/venv-python -m scripts.validate --pre",
                "title": "was changed since",
            },
        ]
        rows = [{**row, "created_timestamp": created} for row in rows]
        monkeypatch.setattr(census_mod, "read_open_recs", lambda **kwargs: rows)
        commit = {"sha": "abc", "date": "2026-11-01T00:00:00Z", "files": ["docs/PROJECT_CONTEXT.md"]}
        monkeypatch.setattr(census_mod, "collect_recent_commits", lambda **kwargs: [commit])
        monkeypatch.setattr(cli, "_current_main_sha", lambda repo_root: "deadbeef")
        monkeypatch.setattr(
            probe_mod,
            "run_all",
            lambda payload, **kwargs: {
                "main_sha": "deadbeef",
                "isolation_available": True,
                "verdicts": {entry["id"]: probe_mod.PASS for entry in payload},
            },
        )
        for stage in (["census"], ["probe"], ["escalate", "--dry-run"]):
            assert cli.main([*stage, "--artifact-dir", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        for source in (
            escalate_mod.SOURCE_VACUOUS_PROBE,
            escalate_mod.SOURCE_ACCEPTANCE_QUALITY,
            escalate_mod.SOURCE_DEPENDENCY_REF,
            escalate_mod.SOURCE_PREMISE_DEAD,
        ):
            assert f"{source}: 1 findings" in out

    def test_refused_close_prints_the_other_classes_and_exits_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        handoff = {"probe_payload": [{"id": "rec-1", "acceptance": "x", "acceptance_sha256": "h"}]}
        (tmp_path / cli._CENSUS_ARTIFACT).write_text(json.dumps(handoff))
        (tmp_path / cli._PROBE_ARTIFACT).write_text(json.dumps({"main_sha": "x", "isolation_available": True, "verdicts": {}}))
        first, *rest = escalate_mod.ALL_SOURCES
        rows = [{"id": f"rec-{s}", "source": s, "status": "open"} for s in escalate_mod.ALL_SOURCES]
        monkeypatch.setattr(census_mod, "read_open_recs", lambda **kwargs: rows)
        monkeypatch.setattr(census_mod, "collect_recent_commits", lambda **kwargs: [])
        monkeypatch.setattr(escalate_mod, "build_findings", lambda *a, **k: {s: [] for s in escalate_mod.ALL_SOURCES})

        def update_rec(rec_id: str, fields: dict[str, Any], **kwargs: Any) -> bool:
            if rec_id == f"rec-{first}":
                raise AcceptanceVerdictRefused(f"{rec_id}: acceptance is no registered probe")
            return True

        monkeypatch.setattr("scripts.ops_data_portal.update_rec", update_rec)
        assert cli.main(["escalate", "--artifact-dir", str(tmp_path)]) == 1
        out, err = capsys.readouterr()
        assert f"[backlog_health] FAIL: 1 refused close(s): {first}: rec-{first}: acceptance is no registered probe" in err
        assert [line for line in out.splitlines() if "action=close" in line] == [
            f"{s}: 0 findings (action=close, rec_id=rec-{s})" for s in rest
        ]

    def test_missing_probe_artifact_raises(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / cli._CENSUS_ARTIFACT).write_text(json.dumps({"probe_payload": []}))
        parser = cli.build_parser()
        args = parser.parse_args(["escalate", "--artifact-dir", str(tmp_path)])
        with pytest.raises(RuntimeError, match="expected artifact not found"):
            cli.cmd_escalate(args)


class TestAssertClear:
    def _setup(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        handoff = {"probe_payload": [{"id": "rec-1", "acceptance": "x", "acceptance_sha256": "h"}]}
        (tmp_path / cli._CENSUS_ARTIFACT).write_text(json.dumps(handoff))
        (tmp_path / cli._PROBE_ARTIFACT).write_text(json.dumps({"main_sha": "x", "isolation_available": True, "verdicts": {}}))
        monkeypatch.setattr(census_mod, "read_open_recs", lambda **kwargs: [{"id": "rec-1", "status": "open"}])
        monkeypatch.setattr(census_mod, "collect_recent_commits", lambda **kwargs: [])
        return tmp_path

    def _args(self, tmp_path: Path, source: str) -> Any:
        return cli.build_parser().parse_args(["escalate", "--artifact-dir", str(tmp_path), "--assert-clear", source])

    def _counts(self, monkeypatch: pytest.MonkeyPatch, **counts: int) -> None:
        results = {s: {"action": "dry_run", "rec_id": None, "count": counts.get(s, 0)} for s in escalate_mod.ALL_SOURCES}
        monkeypatch.setattr(escalate_mod, "run_all_episodes", lambda *a, **k: results)

    def test_zero_findings_exits_zero(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._counts(monkeypatch, backlog_health_premise_dead=4)
        args = self._args(self._setup(tmp_path, monkeypatch), escalate_mod.SOURCE_DEPENDENCY_REF)
        assert cli.cmd_escalate(args) == 0

    def test_findings_exit_one(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._counts(monkeypatch, **{escalate_mod.SOURCE_VACUOUS_PROBE: 2})
        args = self._args(self._setup(tmp_path, monkeypatch), escalate_mod.SOURCE_VACUOUS_PROBE)
        assert cli.cmd_escalate(args) == 1

    def test_missing_artifact_is_unmeasurable(self, tmp_path: Path) -> None:
        assert cli.cmd_escalate(self._args(tmp_path, escalate_mod.SOURCE_VACUOUS_PROBE)) == 2

    def test_unreadable_warehouse_is_unmeasurable(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        args = self._args(self._setup(tmp_path, monkeypatch), escalate_mod.SOURCE_VACUOUS_PROBE)
        for error in (RuntimeError("malformed row"), ConnectionError("reader down")):

            def boom(**kwargs: Any) -> Any:
                raise error

            monkeypatch.setattr(census_mod, "read_open_recs", boom)
            assert cli.cmd_escalate(args) == 2

    def test_assert_clear_writes_nothing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        ids = {s: ["rec-1"] for s in escalate_mod.ALL_SOURCES}
        monkeypatch.setattr(escalate_mod, "build_findings", lambda *a, **k: ids)
        writes = MagicMock()
        monkeypatch.setattr(escalate_mod.rec_episode, "run_episode", writes)
        args = self._args(self._setup(tmp_path, monkeypatch), escalate_mod.SOURCE_PREMISE_DEAD)
        assert cli.cmd_escalate(args) == 1
        writes.assert_not_called()

    def test_each_backlog_probe_names_its_own_source(self) -> None:
        from scripts.ops_portal.rec_write_guidance import load_source_registry

        entries = {e["canonical_id"]: e for e in load_source_registry()}
        for source in escalate_mod.ALL_SOURCES:
            probes = entries[source]["acceptance_probes"]
            assert len(probes) == 1 and probes[0].endswith(f"--assert-clear {source}")


class TestMainLoudFailure:
    def test_runtime_error_is_caught_and_reported_nonzero(self, tmp_path: Path) -> None:
        exit_code = cli.main(["probe", "--artifact-dir", str(tmp_path)])
        assert exit_code == 1

    def test_default_artifact_dir_is_used_when_unset(self) -> None:
        default_dir = cli._default_artifact_dir()
        assert default_dir.name == "backlog_health"

    def test_main_falls_back_to_default_artifact_dir(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(cli, "_default_artifact_dir", lambda: tmp_path)
        monkeypatch.setattr(
            census_mod,
            "run_census",
            lambda **kwargs: {"counts": {}, "buckets": {}, "probe_payload": [], "recent_commits": [], "open_rows": []},
        )
        exit_code = cli.main(["census"])
        assert exit_code == 0
        assert (tmp_path / cli._CENSUS_ARTIFACT).is_file()


class TestCurrentMainSha:
    def test_resolves_head_sha_in_a_real_git_repo(self) -> None:
        sha = cli._current_main_sha(Path(__file__).resolve().parent.parent)
        assert len(sha) == 40
        assert sha.strip() == sha

    def test_raises_on_a_non_git_directory(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match="git rev-parse HEAD failed"):
            cli._current_main_sha(tmp_path)
