"""Tests for validate_executor_boundary() -- Decision 44 enforcement (mirror of
scripts/checks/executor/validate_executor_boundary.py, rec-2709 Wave 1)."""

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from scripts.checks import _common, registry
from scripts.checks.executor.validate_executor_boundary import validate_executor_boundary
from scripts.paths import current, use_project
from tests.fixtures.project_root import make_fixture_project

CAPABILITIES = Path("config/agent/executor/capabilities.yaml")


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    root = make_fixture_project(tmp_path)
    (root / CAPABILITIES).parent.mkdir(parents=True)
    shutil.copy(current().project_root / CAPABILITIES, root / CAPABILITIES)
    with use_project(root):
        yield root


class TestValidateExecutorBoundary:
    """Tests for validate_executor_boundary() -- Decision 44 enforcement."""

    _VALID_REC = {
        "id": "rec-001",
        "date": "2026-01-01",
        "title": "Test boundary rec",
        "source": "executor-supervision",
        "effort": "XS",
        "priority": "High",
        "status": "open",
        "automatable": True,
        "risk": "low",
        "file": "scripts/llm/client.py",
        "context": "Some context about the LLM client module.",
        "acceptance": "`python -m pytest tests/test_llm_client.py -x -q`",
    }

    def _write_jsonl(self, project: Path, entries: list[dict]) -> Path:
        log_dir = project / "logs"
        log_dir.mkdir(parents=True)
        recs_path = log_dir / ".recommendations-log.jsonl"
        recs_path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
        return recs_path

    def test_boundary_violation_detected(self, project: Path) -> None:
        """Open rec with boundary file + automatable:true is reported as a violation."""
        import copy

        rec = copy.deepcopy(self._VALID_REC)
        # file matches the "scripts/llm/client.py" pattern, automatable:True, status:open
        self._write_jsonl(project, [rec])
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert "Executor boundary validation" in failed

    def test_boundary_compliant_passes(self, project: Path) -> None:
        """Open rec with boundary file but automatable:false passes."""
        import copy

        rec = copy.deepcopy(self._VALID_REC)
        rec["automatable"] = False
        self._write_jsonl(project, [rec])
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert failed == []

    def test_non_boundary_file_ignored(self, project: Path) -> None:
        """Open rec targeting a non-boundary file with automatable:true passes."""
        import copy

        rec = copy.deepcopy(self._VALID_REC)
        rec["file"] = "scripts/session/postflight.py"
        rec["acceptance"] = "`python -m pytest tests/test_session_postflight.py -x -q`"
        self._write_jsonl(project, [rec])
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert failed == []

    def test_closed_rec_ignored(self, project: Path) -> None:
        """Closed rec with boundary file + automatable:true is not flagged."""
        import copy

        rec = copy.deepcopy(self._VALID_REC)
        rec["status"] = "closed"
        self._write_jsonl(project, [rec])
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert failed == []

    def test_missing_jsonl_skips_gracefully(self, project: Path) -> None:
        """Missing JSONL file does not raise, does not append to failed, and declares skipped() (Decision 170)."""
        with registry.outcome_scope("validate_executor_boundary"):
            failed: list[str] = []
            validate_executor_boundary(failed)
            declaration = registry.pop_declaration()
        assert failed == []
        assert declaration is not None
        assert declaration.kind == "skipped"
        assert "Decision 215" in declaration.reason
        assert "rec-4236" in declaration.reason

    def test_boundary_pattern_in_acceptance_only_not_flagged(self, project: Path) -> None:
        """A boundary pattern in the acceptance command but NOT the file is not a violation.

        Regression for the rec-2048 false positive: validate_executor_boundary previously
        substring-matched boundary patterns against the acceptance command text, so a rec
        targeting a benign file (docs/ROADMAP-PLATFORM.yaml) whose acceptance greps for a
        string containing a boundary filename ('DECISIONS.md') was wrongly flagged. The
        check now matches the `file` field only.
        """
        import copy

        rec = copy.deepcopy(self._VALID_REC)
        rec["file"] = "docs/ROADMAP-PLATFORM.yaml"
        rec["acceptance"] = "`grep -c 'does NOT touch DECISIONS.md' docs/ROADMAP-PLATFORM.yaml`"
        self._write_jsonl(project, [rec])
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert failed == []


class TestUnreadableRecommendationsLog:
    """The OSError arm of validate_executor_boundary (validate_executor_boundary.py:64-67):
    a path that exists but cannot be read must be reported, never silently treated as clean."""

    def test_unreadable_jsonl_appends_a_failure(self, project: Path, capsys) -> None:
        # A directory at the JSONL path: exists() is True, read_text() raises IsADirectoryError
        # (an OSError) -- no mock needed, so the arm is driven by the real filesystem.
        (project / "logs" / ".recommendations-log.jsonl").mkdir(parents=True)
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert failed == ["Executor boundary validation"]
        assert "ERROR: Could not read JSONL file:" in capsys.readouterr().out


class TestLineLevelTolerance:
    """The per-line tolerance branches (a blank line, a `#` comment line, and a line that is not
    JSON) are skipped rather than raised on -- and skipping them is not a silent pass: the one
    well-formed boundary rec in the same file is still reported."""

    def test_blank_comment_and_malformed_lines_are_skipped(self, project: Path) -> None:
        rec = {
            "id": "rec-002",
            "status": "open",
            "automatable": True,
            "file": "scripts/llm/client.py",
        }
        log_dir = project / "logs"
        log_dir.mkdir(parents=True)
        (log_dir / ".recommendations-log.jsonl").write_text(
            "\n# a comment line\n{ not json at all\n" + json.dumps(rec) + "\n",
            encoding="utf-8",
        )
        failed: list[str] = []
        validate_executor_boundary(failed)
        assert failed == ["Executor boundary validation"]


def test_list_and_log_are_read_from_one_root(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = {"id": "rec-003", "status": "open", "automatable": True, "file": "scripts/llm/client.py"}
    log = project / "logs" / ".recommendations-log.jsonl"
    log.parent.mkdir()
    log.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path / "elsewhere")
    failed: list[str] = []
    validate_executor_boundary(failed)
    assert failed == ["Executor boundary validation"]


def test_pattern_list_is_read_from_the_project_root(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / CAPABILITIES).parent.mkdir(parents=True)
    shutil.copy(project / CAPABILITIES, elsewhere / CAPABILITIES)
    monkeypatch.setattr(_common, "ROOT", elsewhere)
    (project / CAPABILITIES).write_text("boundary_patterns: [only/this/project/lists/it.py]\n", encoding="utf-8")
    rec = {"id": "rec-004", "status": "open", "automatable": True, "file": "only/this/project/lists/it.py"}
    log = project / "logs" / ".recommendations-log.jsonl"
    log.parent.mkdir()
    log.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    failed: list[str] = []
    validate_executor_boundary(failed)
    assert failed == ["Executor boundary validation"]
