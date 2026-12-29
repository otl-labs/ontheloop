"""Tests for .claude/hooks/edit_scope_guard.py -- 100% coverage."""

from __future__ import annotations

import importlib
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.session import protected_action_match

# The hook lives outside the normal package tree; import by path.
_HOOK_PATH = Path(__file__).parent.parent / ".claude" / "hooks" / "edit_scope_guard.py"
_SPEC = importlib.util.spec_from_file_location("edit_scope_guard", _HOOK_PATH)
_MOD = importlib.util.module_from_spec(_SPEC)  # type: ignore[arg-type]
_SPEC.loader.exec_module(_MOD)  # type: ignore[union-attr]

_active_plan_path = _MOD._active_plan_path
_scope_from_plan = _MOD._scope_from_plan
_file_is_in_scope = _MOD._file_is_in_scope
main = _MOD.main

# The key each edit tool sends its target under. A tool added to EDIT_TOOLS needs a row here.
_PATH_KEY = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    (root / ".claude").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.setattr(sys, "path", list(sys.path))
    return root


def _run_main(payload: dict, *, env_plan: str | None = None) -> tuple[int, str]:
    """Invoke main() with the given payload dict; return (exit_code, stderr)."""
    stdin_text = json.dumps(payload)
    stderr_buf = io.StringIO()

    env_patch = {"CLAUDE_ACTIVE_PLAN": env_plan} if env_plan is not None else {}
    # Always clear CLAUDE_ACTIVE_PLAN from the real environment unless explicitly set.
    if env_plan is None:
        env_patch["CLAUDE_ACTIVE_PLAN"] = ""

    with (
        patch("sys.stdin", io.StringIO(stdin_text)),
        patch("sys.stderr", stderr_buf),
        patch.dict("os.environ", env_patch),
    ):
        code = main()

    return code, stderr_buf.getvalue()


# ---------------------------------------------------------------------------
# main() -- malformed JSON input
# ---------------------------------------------------------------------------


class TestMainMalformedJson:
    def test_defensive_allow_on_bad_json(self) -> None:
        """Malformed JSON input -> exit 0 ALLOW (defensive, per never_on_main precedent)."""
        with (
            patch("sys.stdin", io.StringIO("not-json!!!")),
            patch.dict("os.environ", {"CLAUDE_ACTIVE_PLAN": ""}),
        ):
            code = main()
        assert code == 0


# ---------------------------------------------------------------------------
# main() -- non-mutating tools always allowed
# ---------------------------------------------------------------------------


class TestMainNonMutatingTool:
    def test_bash_always_allowed(self) -> None:
        """Non-mutating tool (Bash) passes even when an active plan is set."""
        payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
        code, _ = _run_main(payload, env_plan="/nonexistent/PLAN.yaml")
        assert code == 0

    def test_read_always_allowed(self) -> None:
        """Read tool is not a mutating tool; must always allow."""
        payload = {"tool_name": "Read", "tool_input": {"file_path": "scripts/validate.py"}}
        code, _ = _run_main(payload, env_plan="/nonexistent/PLAN.yaml")
        assert code == 0


# ---------------------------------------------------------------------------
# main() -- no active plan -> allow all edits
# ---------------------------------------------------------------------------


class TestMainNoActivePlan:
    def test_allow_edit_when_no_env_and_no_marker(self, tmp_path: Path) -> None:
        """No CLAUDE_ACTIVE_PLAN env and no marker file -> allow every edit."""
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, stderr = _run_main(payload)  # env_plan=None -> CLAUDE_ACTIVE_PLAN=""
        assert code == 0
        assert "BLOCKED" not in stderr

    def test_allow_write_when_no_env_and_no_marker(self) -> None:
        """No plan declared -> Write tool is also unconditionally allowed."""
        payload = {
            "tool_name": "Write",
            "tool_input": {"file_path": "docs/new_doc.md"},
        }
        code, _ = _run_main(payload)
        assert code == 0


# ---------------------------------------------------------------------------
# main() -- active plan, file in scope -> allow
# ---------------------------------------------------------------------------


class TestMainFileInScope:
    def test_allow_file_in_scope_dict_entry(self, tmp_path: Path) -> None:
        """File matching a dict scope entry (with 'file' key) -> exit 0 ALLOW."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - file: scripts/validate.py\n",
            encoding="utf-8",
        )
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, stderr = _run_main(payload, env_plan=str(plan))
        assert code == 0
        assert "BLOCKED" not in stderr

    def test_allow_file_in_scope_string_entry(self, tmp_path: Path) -> None:
        """File matching a plain-string scope entry -> exit 0 ALLOW."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - scripts/import_governance.py\n",
            encoding="utf-8",
        )
        payload = {
            "tool_name": "Write",
            "tool_input": {"file_path": "scripts/import_governance.py"},
        }
        code, _ = _run_main(payload, env_plan=str(plan))
        assert code == 0

    def test_allow_file_under_scoped_directory(self, tmp_path: Path) -> None:
        """File beneath a scoped directory prefix -> exit 0 ALLOW."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - tests/\n",
            encoding="utf-8",
        )
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "tests/test_validate.py"},
        }
        code, _ = _run_main(payload, env_plan=str(plan))
        assert code == 0

    def test_allow_multiline_scope(self, tmp_path: Path) -> None:
        """Multiple scope entries: file matches the second entry."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - file: scripts/validate.py\n  - file: scripts/import_governance.py\n",
            encoding="utf-8",
        )
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/import_governance.py"},
        }
        code, _ = _run_main(payload, env_plan=str(plan))
        assert code == 0

    def test_allow_no_file_path_in_payload(self, tmp_path: Path) -> None:
        """Active plan set, but payload has no file_path -> allow (nothing to check)."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("scope:\n  - scripts/validate.py\n", encoding="utf-8")
        payload = {"tool_name": "Edit", "tool_input": {}}
        code, _ = _run_main(payload, env_plan=str(plan))
        assert code == 0


# ---------------------------------------------------------------------------
# main() -- active plan, file NOT in scope -> deny (exit 2)
# ---------------------------------------------------------------------------


class TestMainFileOutOfScope:
    def test_deny_file_outside_scope(self, tmp_path: Path) -> None:
        """File not in scope -> exit 2 DENY with BLOCKED message."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - file: scripts/validate.py\n",
            encoding="utf-8",
        )
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/execute_recommendation.py"},
        }
        code, stderr = _run_main(payload, env_plan=str(plan))
        assert code == 2
        assert "BLOCKED" in stderr

    def test_deny_multiedit_out_of_scope(self, tmp_path: Path) -> None:
        """MultiEdit on out-of-scope file -> exit 2."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("scope:\n  - scripts/validate.py\n", encoding="utf-8")
        payload = {
            "tool_name": "MultiEdit",
            "tool_input": {"file_path": "scripts/ops_data_portal.py"},
        }
        code, _ = _run_main(payload, env_plan=str(plan))
        assert code == 2

    def test_deny_notebook_edit_out_of_scope(self, tmp_path: Path) -> None:
        """NotebookEdit on out-of-scope file -> exit 2."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("scope:\n  - notebooks/\n", encoding="utf-8")
        payload = {
            "tool_name": "NotebookEdit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, _ = _run_main(payload, env_plan=str(plan))
        assert code == 2


# ---------------------------------------------------------------------------
# main() -- active plan unreadable/unparseable -> fail-closed deny
# ---------------------------------------------------------------------------


class TestMainFailClosed:
    def test_deny_when_plan_file_missing(self) -> None:
        """Plan path set but file doesn't exist -> fail-closed exit 2."""
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, stderr = _run_main(payload, env_plan="/nonexistent/PLAN-does-not-exist.yaml")
        assert code == 2
        assert "BLOCKED" in stderr

    def test_deny_when_plan_is_invalid_yaml(self, tmp_path: Path) -> None:
        """Plan file contains invalid YAML -> fail-closed exit 2."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("not: valid: yaml: :\n", encoding="utf-8")
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, stderr = _run_main(payload, env_plan=str(plan))
        assert code == 2
        assert "BLOCKED" in stderr

    def test_deny_when_plan_is_not_a_dict(self, tmp_path: Path) -> None:
        """Plan YAML is a list (not a dict) -> fail-closed exit 2."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("- item1\n- item2\n", encoding="utf-8")
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, stderr = _run_main(payload, env_plan=str(plan))
        assert code == 2
        assert "BLOCKED" in stderr


# ---------------------------------------------------------------------------
# main() -- active plan's own path is exempt from its own Scope
# ---------------------------------------------------------------------------


class TestActivePlanSelfEditExempt:
    def test_allow_edit_to_active_plans_own_path(self, tmp_path: Path) -> None:
        """The active plan's own path is allowed even though it is not listed in its own Scope
        -- the implement flow edits the plan file itself to set implementation_declared."""
        plan = tmp_path / "PLAN-self-edit.yaml"
        plan.write_text("scope:\n  - scripts/validate.py\n", encoding="utf-8")
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": str(plan)},
        }
        code, stderr = _run_main(payload, env_plan=str(plan))
        assert code == 0
        assert "BLOCKED" not in stderr

    def test_allow_write_to_active_plans_own_relative_path(self, project: Path) -> None:
        """The exemption applies regardless of whether the tool call names the plan absolutely
        or (after root-prefix stripping) relatively -- both normalise to the same rel_path."""
        plan = project / "docs" / "plans" / "PLAN-self-edit-rel.yaml"
        plan.parent.mkdir(parents=True)
        plan.write_text("scope:\n  - scripts/validate.py\n", encoding="utf-8")
        payload = {
            "tool_name": "Write",
            "tool_input": {"file_path": "docs/plans/PLAN-self-edit-rel.yaml"},
        }
        code, _ = _run_main(payload, env_plan="docs/plans/PLAN-self-edit-rel.yaml")
        assert code == 0

    def test_still_denies_a_file_outside_scope_and_not_the_active_plan(self, tmp_path: Path) -> None:
        """The exemption is narrow: a file that is neither in Scope nor the active plan's own
        path is still denied fail-closed."""
        plan = tmp_path / "PLAN-self-edit-deny.yaml"
        plan.write_text("scope:\n  - scripts/validate.py\n", encoding="utf-8")
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/execute_recommendation.py"},
        }
        code, stderr = _run_main(payload, env_plan=str(plan))
        assert code == 2
        assert "BLOCKED" in stderr

    def test_no_active_plan_case_still_allows_everything(self) -> None:
        """No active plan declared -> the exemption logic never engages; every edit is allowed,
        unaffected by this addition."""
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "docs/plans/PLAN-anything.yaml"},
        }
        code, _ = _run_main(payload)  # env_plan=None -> no active plan
        assert code == 0


# ---------------------------------------------------------------------------
# main() -- marker file path (no env var)
# ---------------------------------------------------------------------------


class TestMainMarkerFile:
    def test_marker_file_activates_plan(self, tmp_path: Path, project: Path) -> None:
        """Active plan path read from .claude/active_plan marker file."""
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("scope:\n  - scripts/validate.py\n", encoding="utf-8")
        marker = project / ".claude" / "active_plan"
        marker.write_text(str(plan), encoding="utf-8")

        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/execute_recommendation.py"},
        }
        code, stderr = _run_main(payload)
        assert code == 2
        assert "BLOCKED" in stderr

    def test_empty_marker_file_means_no_plan(self, project: Path) -> None:
        """Empty marker file content -> treated as no active plan."""
        marker = project / ".claude" / "active_plan"
        marker.write_text("   \n", encoding="utf-8")  # whitespace only

        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": "scripts/validate.py"},
        }
        code, _ = _run_main(payload)
        assert code == 0


# ---------------------------------------------------------------------------
# _active_plan_path
# ---------------------------------------------------------------------------


class TestActivePlanPath:
    def test_returns_none_when_neither_env_nor_marker(self, project: Path) -> None:
        with patch.dict("os.environ", {"CLAUDE_ACTIVE_PLAN": ""}):
            assert _active_plan_path(project) is None

    def test_env_absolute_path_returned_as_is(self, tmp_path: Path, project: Path) -> None:
        abs_path = str(tmp_path / "PLAN.yaml")
        with patch.dict("os.environ", {"CLAUDE_ACTIVE_PLAN": abs_path}):
            result = _active_plan_path(project)
        assert result == Path(abs_path)

    def test_env_relative_path_resolved_from_root(self, project: Path) -> None:
        with patch.dict("os.environ", {"CLAUDE_ACTIVE_PLAN": "docs/plans/PLAN-foo.yaml"}):
            result = _active_plan_path(project)
        assert result == project / "docs" / "plans" / "PLAN-foo.yaml"

    def test_marker_file_relative_resolved_from_root(self, project: Path) -> None:
        marker = project / ".claude" / "active_plan"
        marker.write_text("docs/plans/PLAN-bar.yaml", encoding="utf-8")
        with patch.dict("os.environ", {"CLAUDE_ACTIVE_PLAN": ""}):
            result = _active_plan_path(project)
        assert result == project / "docs" / "plans" / "PLAN-bar.yaml"


# ---------------------------------------------------------------------------
# _scope_from_plan
# ---------------------------------------------------------------------------


class TestScopeFromPlan:
    def test_dict_entries_with_file_key(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - file: scripts/validate.py\n  - file: tests/test_validate.py\n",
            encoding="utf-8",
        )
        result = _scope_from_plan(plan)
        assert result == ["scripts/validate.py", "tests/test_validate.py"]

    def test_string_entries(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("scope:\n  - scripts/validate.py\n  - tests/\n", encoding="utf-8")
        result = _scope_from_plan(plan)
        assert result == ["scripts/validate.py", "tests/"]

    def test_mixed_entries(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - file: scripts/validate.py\n  - tests/\n",
            encoding="utf-8",
        )
        result = _scope_from_plan(plan)
        assert result == ["scripts/validate.py", "tests/"]

    def test_dict_entry_without_file_key_skipped(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text(
            "scope:\n  - reason: no file key here\n  - file: scripts/validate.py\n",
            encoding="utf-8",
        )
        result = _scope_from_plan(plan)
        assert result == ["scripts/validate.py"]

    def test_returns_empty_list_when_scope_absent(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("title: A plan with no scope\n", encoding="utf-8")
        result = _scope_from_plan(plan)
        assert result == []

    def test_returns_none_on_file_not_found(self, tmp_path: Path) -> None:
        missing = tmp_path / "PLAN-nonexistent.yaml"
        assert _scope_from_plan(missing) is None

    def test_returns_none_on_invalid_yaml(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("not: valid: yaml: :\n", encoding="utf-8")
        assert _scope_from_plan(plan) is None

    def test_returns_none_when_yaml_is_not_dict(self, tmp_path: Path) -> None:
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("- just\n- a\n- list\n", encoding="utf-8")
        assert _scope_from_plan(plan) is None


# ---------------------------------------------------------------------------
# _file_is_in_scope
# ---------------------------------------------------------------------------


class TestFileIsInScope:
    def test_exact_match(self) -> None:
        assert _file_is_in_scope("scripts/validate.py", ["scripts/validate.py"])

    def test_prefix_match_with_trailing_slash(self) -> None:
        assert _file_is_in_scope("tests/test_validate.py", ["tests/"])

    def test_prefix_match_without_trailing_slash(self) -> None:
        assert _file_is_in_scope("tests/test_validate.py", ["tests"])

    def test_no_match_returns_false(self) -> None:
        assert not _file_is_in_scope("scripts/other.py", ["scripts/validate.py"])

    def test_leading_slash_stripped(self) -> None:
        assert _file_is_in_scope("/scripts/validate.py", ["/scripts/validate.py"])

    def test_partial_name_not_a_match(self) -> None:
        """'scripts/validate' should NOT match 'scripts/validate_extra.py'."""
        assert not _file_is_in_scope("scripts/validate_extra.py", ["scripts/validate"])

    def test_empty_scope_always_false(self) -> None:
        assert not _file_is_in_scope("scripts/validate.py", [])


class TestEditToolsHome:
    def test_edit_tools_come_from_the_one_home(self, project: Path) -> None:
        assert _MOD._edit_tools(project) is protected_action_match.EDIT_TOOLS

    def test_degraded_import_still_gates_edits(self, tmp_path: Path, project: Path, monkeypatch) -> None:
        monkeypatch.setitem(sys.modules, "scripts.session.protected_action_match", None)
        spec = importlib.util.spec_from_file_location("edit_scope_guard_degraded", _HOOK_PATH)
        fresh = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(fresh)  # type: ignore[union-attr]
        assert fresh._edit_tools(project) is None
        monkeypatch.delenv("CLAUDE_ACTIVE_PLAN", raising=False)

        def call(payload: dict) -> int:
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stderr", io.StringIO()):
                return fresh.main()

        plan = tmp_path / "plan.yaml"
        plan.write_text("scope:\n- file: nothing/here.py\n", encoding="utf-8")
        outside = {"file_path": "other/file.py"}
        no_plan = call({"tool_name": "Edit", "tool_input": outside})
        monkeypatch.setenv("CLAUDE_ACTIVE_PLAN", str(plan))
        assert call({"tool_name": "MultiEdit", "tool_input": outside}) == 2
        assert call({"tool_name": "Read", "tool_input": outside}) == 2
        assert call({"tool_name": "Bash", "tool_input": {"command": "ls"}}) == 0
        assert no_plan == 0


class TestEveryEditToolIsGatedByItsOwnPathKey:
    def test_each_edit_tool_is_judged_by_the_key_it_sends(self, tmp_path: Path) -> None:
        """Every edit tool, called with only its own path key: outside the scope is denied by name, inside is allowed."""
        assert set(_PATH_KEY) == protected_action_match.EDIT_TOOLS
        plan = tmp_path / "PLAN.yaml"
        plan.write_text("scope:\n  - file: notebooks/in.ipynb\n", encoding="utf-8")
        for tool, key in _PATH_KEY.items():
            code, stderr = _run_main({"tool_name": tool, "tool_input": {key: "notebooks/out.ipynb"}}, env_plan=str(plan))
            assert (code, "'notebooks/out.ipynb' is outside" in stderr) == (2, True), tool
            code, stderr = _run_main({"tool_name": tool, "tool_input": {key: "notebooks/in.ipynb"}}, env_plan=str(plan))
            assert (code, stderr) == (0, ""), tool


def _project(tmp_path: Path) -> tuple[Path, Path]:
    """A project whose plan scopes tests/, reached by its real path and through a symlink. `.` and `..` open nothing."""
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "AGENTS.md").write_text("", encoding="utf-8")
    (root / "docs" / "PLAN.yaml").write_text("scope:\n  - file: tests/\n  - file: .\n  - file: ..\n", encoding="utf-8")
    (root / "tests" / "link.md").symlink_to(root / "AGENTS.md")
    alias = tmp_path / "alias"
    alias.symlink_to(root)
    return root, alias


def test_dot_dot_path_is_judged_by_the_file_it_reaches(tmp_path: Path) -> None:
    root, alias = _project(tmp_path)
    refused = [
        f"{root}/tests/../AGENTS.md",
        "tests/../AGENTS.md",
        f"{root}/tests/link.md",
        f"{root}/tests/../../tests/x.py",
        "/tests/x.py",
        f"{root}X/tests/x.py",
    ]
    allowed = [f"{root}/tests/x.py", f"{alias}/tests/x.py", f"{root}/docs/../tests/x.py", f"{root}/tests/../docs/PLAN.yaml"]
    for base in (root, alias):
        with patch.dict("os.environ", {"CLAUDE_PROJECT_DIR": str(base)}):
            for key in ("file_path", "notebook_path"):
                for expected, targets in ((2, refused), (0, allowed)):
                    for target in targets:
                        payload = {"tool_name": "Edit", "tool_input": {key: target}}
                        assert _run_main(payload, env_plan="docs/PLAN.yaml")[0] == expected, (base.name, key, target)


def test_a_call_that_cannot_be_judged_is_refused_under_a_plan(tmp_path: Path) -> None:
    root, _ = _project(tmp_path)
    inputs = [{"file_path": ["tests/x.py"]}, {"file_path": 7}, {"file_path": "tests/a\0b"}, ["tests/x.py"]]
    with patch.dict("os.environ", {"CLAUDE_PROJECT_DIR": str(root)}):
        for tool_input in inputs:
            payload = {"tool_name": "Edit", "tool_input": tool_input}
            code, stderr = _run_main(payload, env_plan="docs/PLAN.yaml")
            assert (code, stderr.splitlines()[-1]) == (2, "HOOK-BLOCK v1 hook=edit_scope_guard"), tool_input
            assert _run_main(payload) == (0, ""), tool_input
        payload = {"tool_name": "Edit", "tool_input": {"file_path": "tests/x.py"}}
        (root / ".claude" / "active_plan").mkdir(parents=True)
        assert _run_main(payload)[0] == 2
