"""Every hook finds its project through CLAUDE_PROJECT_DIR, never its own file location (rec-5955, T4.40 c19)."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from tests.fixtures import protected_action_repos as fx

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / ".claude" / "hooks"
VAR = "CLAUDE_PROJECT_DIR"
READER = "_project_dir"
SOURCES = {p.name: p.read_text(encoding="utf-8") for p in sorted(HOOKS.glob("*.py"))}
READERS = {
    "edit_scope_guard.py",
    "handoff_evidence_gate.py",
    "hook_canary.py",
    "merge_gate.py",
    "never_on_main.py",
    "plugin_hooks.py",
    "protected_action_gate.py",
    "rec_writer_tripwire.py",
    "session_end_log_turn.py",
    "stop_log_turn.py",
    "validate_launch_guard.py",
}


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"{name}_project_dir", HOOKS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def _run(cmd: list[str], payload: object, cwd: Path, project: str | None, **extra: str) -> subprocess.CompletedProcess[str]:
    dropped = (VAR, "PYTHONPATH", "OTL_PROJECT_ROOT", "GITHUB_ACTIONS", "AWS_PROFILE", "CLAUDE_ACTIVE_PLAN")
    env = {k: v for k, v in os.environ.items() if k not in dropped} | extra
    if project is not None:
        env[VAR] = project
    return subprocess.run(
        cmd, input=json.dumps(payload), cwd=cwd, env=env, capture_output=True, text=True, timeout=60, check=False
    )


def _strays(text: str) -> tuple[list[str], list[int]]:
    """(ast dumps of the _project_dir functions, lines outside one that read the variable)."""
    tree = ast.parse(text)
    readers = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == READER]
    inside = {id(n) for reader in readers for n in ast.walk(reader)}
    lines = []
    for node in ast.walk(tree):
        if id(node) in inside:
            continue
        args = node.args[:1] if isinstance(node, ast.Call) else [node.slice] if isinstance(node, ast.Subscript) else []
        if any(isinstance(a, ast.Constant) and a.value == VAR for a in args):
            lines.append(node.lineno)
    return [ast.dump(r) for r in readers], lines


def test_hooks_hold_zero_roots() -> None:
    for name, text in SOURCES.items():
        assert root_sites(text)[0] == [], name
        assert not [n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Name) and n.id == "__file__"], name


def test_hooks_hold_zero_gated_literals() -> None:
    gated = _repo_paths.gated_counter(ROOT, "HEAD")
    assert gated(".claude/hooks/plugin_hooks.py", 'P = "docs/contracts/protected-actions.yaml"\n', "head"), "counter is live"
    for name, text in SOURCES.items():
        assert gated(f".claude/hooks/{name}", text, "head") == [], name


def test_project_dir_reader_is_identical() -> None:
    found = {name: _strays(text) for name, text in SOURCES.items()}
    assert {name: lines for name, (_readers, lines) in found.items() if lines} == {}
    readers = {name: dumps for name, (dumps, _lines) in found.items() if dumps}
    assert set(readers) == READERS
    assert len({dump for dumps in readers.values() for dump in dumps}) == 1


def test_no_hook_imports_scripts_at_module_level() -> None:
    for name, text in SOURCES.items():
        for node in ast.parse(text).body:
            found = [n for n in ast.walk(node) if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("scripts")]
            lazy = isinstance(node, (ast.FunctionDef, ast.ClassDef))
            typing_only = isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
            assert not found or lazy or typing_only, name


@pytest.fixture
def places(tmp_path: Path) -> tuple[Path, Path, Path]:
    made = tuple(tmp_path / name for name in ("project", "cwd", "payload"))
    for path in made:
        path.mkdir()
    return made  # type: ignore[return-value]


def test_edit_scope_guard_reads_the_project_marker(places: tuple[Path, Path, Path]) -> None:
    project, cwd, other = places
    (project / "scripts").symlink_to(ROOT / "scripts")
    (project / ".claude").mkdir()
    (project / ".claude" / "active_plan").write_text("plan.yaml", encoding="utf-8")
    (project / "plan.yaml").write_text("scope:\n  - file: in.txt\n", encoding="utf-8")
    cmd = [sys.executable, str(HOOKS / "edit_scope_guard.py")]

    def edit(path: Path) -> int:
        payload = {"tool_name": "Write", "cwd": str(other), "tool_input": {"file_path": str(path)}}
        return _run(cmd, payload, cwd, str(project)).returncode

    assert (edit(project / "in.txt"), edit(project / "out.txt")) == (0, 2)
    read = {"tool_name": "Read", "tool_input": {"file_path": str(project / "out.txt")}}
    assert _run(cmd, read, cwd, str(project)).returncode == 0


def test_never_on_main_reads_the_tool_set_from_the_project_dir_only(places: tuple[Path, Path, Path]) -> None:
    _project, cwd, _other = places
    (cwd / "scripts").symlink_to(ROOT / "scripts")
    cmd = [sys.executable, str(HOOKS / "never_on_main.py")]
    read = {"tool_name": "Read", "tool_input": {"file_path": str(cwd / "x")}}
    on_main = {"CLAUDE_HOOK_BRANCH_OVERRIDE": "main"}
    assert _run(cmd, read, cwd, str(ROOT), **on_main).returncode == 0
    assert _run(cmd, read, cwd, None, **on_main).returncode == 2


def test_plugin_render_writes_the_cwd_hooks_file(places: tuple[Path, Path, Path]) -> None:
    project, cwd, _other = places
    for tree in (project, cwd):
        (tree / ".claude" / "hooks").mkdir(parents=True)
        shutil.copy2(ROOT / ".claude" / "settings.json", tree / ".claude" / "settings.json")
    cmd = [sys.executable, str(HOOKS / "plugin_hooks.py"), "render"]
    assert _run(cmd, {}, cwd, str(project)).returncode == 0
    assert (cwd / ".claude/hooks/hooks.json").read_bytes() == (HOOKS / "hooks.json").read_bytes()
    assert not (project / ".claude/hooks/hooks.json").exists()
    (cwd / ".claude" / "settings.json").unlink()
    failed = _run(cmd, {}, cwd, str(project))
    assert failed.returncode == 1 and str(cwd / ".claude" / "settings.json") in failed.stderr


def test_protected_gate_reads_contract_from_project_dir_only(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    guarded, bare = fx.make_repo(tmp_path / "a"), fx.make_repo(tmp_path / "b", contract=False)
    cmd = [sys.executable, "-I", str(HOOKS / "protected_action_gate.py")]

    transcript = tmp_path / "t.jsonl"
    transcript.write_text("", encoding="utf-8")

    def decide(project: Path, cwd: Path) -> str:
        command = {"command": "terraform -chdir=terraform/personal apply"}
        payload = {"tool_name": "Bash", "cwd": str(cwd), "transcript_path": str(transcript), "tool_input": command}
        done = _run(cmd, payload, tmp_path, str(project))
        assert done.returncode == 2, done.stderr
        return done.stderr

    assert "the gate is not merged yet" in decide(bare, guarded)
    assert "tf-state-change" in decide(guarded, bare)
    payload = {"tool_name": "Bash", "cwd": str(guarded), "tool_input": {"command": "terraform plan"}}
    unset = _run(cmd, payload, guarded, None)
    assert unset.returncode == 1 and VAR in unset.stderr


def test_handoff_gate_passes_project_dir_as_base(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from scripts.session import handoff_evidence

    mod, seen = _load("handoff_evidence_gate"), []
    monkeypatch.setenv(VAR, str(tmp_path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    verdict = type("V", (), {"kind": "pass"})
    monkeypatch.setattr(handoff_evidence, "decide_pr", lambda cwd, head, base: seen.append(("pr", base)) or verdict)
    monkeypatch.setattr(handoff_evidence, "decide_remote_write", lambda base, *a: seen.append(("write", base)) or verdict)
    for tool in ("create_pull_request", "delete_file"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": f"mcp__github__{tool}", "tool_input": {}})))
        assert mod.main() == 0
    assert seen == [("pr", tmp_path), ("write", tmp_path)]


_PUSH = {"tool_name": "Bash", "tool_input": {"command": "git push origin HEAD"}}
_MERGE = {"tool_name": "mcp__github__merge_pull_request", "tool_input": {"pullNumber": 1}}
_PLAN = {"tool_name": "Bash", "tool_input": {"command": "terraform plan"}}
_FULL = {"tool_name": "Bash", "tool_input": {"command": "bin/venv-python -m scripts.validate"}}
_EDIT = {"tool_name": "Edit", "tool_input": {"file_path": "x"}}
_LIST = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
_STOP = {"hook_event_name": "Stop", "transcript_path": "/nonexistent/t.jsonl", "session_id": "s"}


def _shim(stem: str) -> list[str]:
    return ["bash", str(HOOKS / f"{stem}.sh")]


def _adapter(stem: str) -> list[str]:
    return [sys.executable, "-I", str(HOOKS / f"{stem}.py")]


MISSING: dict[str, tuple[Callable[[str], list[str]], str, dict[str, Any], int]] = {
    "handoff-shim": (_shim, "handoff_evidence_gate", _PUSH, 2),
    "handoff-adapter": (_adapter, "handoff_evidence_gate", _PUSH, 2),
    "merge-shim": (_shim, "merge_gate", _MERGE, 2),
    "merge-adapter": (_adapter, "merge_gate", _MERGE, 2),
    "protected-shim": (_shim, "protected_action_gate", _PLAN, 2),
    "protected-adapter": (_adapter, "protected_action_gate", _PLAN, 1),
    "launch-shim": (_shim, "validate_launch_guard", _FULL, 2),
    "launch-adapter": (_adapter, "validate_launch_guard", _FULL, 1),
    "edit-scope": (_adapter, "edit_scope_guard", _EDIT, 2),
    "tripwire": (_adapter, "rec_writer_tripwire", _LIST, 0),
    "stop": (_adapter, "stop_log_turn", _STOP, 0),
    "session-end": (_adapter, "session_end_log_turn", _STOP, 0),
}


@pytest.mark.parametrize("value", [None, "relative/dir"])
@pytest.mark.parametrize("case", sorted(MISSING))
def test_missing_project_dir_table(case: str, value: str | None, tmp_path: Path) -> None:
    form, stem, payload, code = MISSING[case]
    done = _run(form(stem), payload, tmp_path, value)
    assert done.returncode == code, done.stderr
    assert VAR in done.stderr and done.stdout == ""


@pytest.mark.parametrize("value", [None, "relative/dir"])
def test_plugin_check_warns_without_the_variable(value: str | None, tmp_path: Path) -> None:
    done = _run([*_adapter("plugin_hooks"), "check"], {}, tmp_path, value, CLAUDE_PLUGIN_ROOT=str(ROOT / ".claude"))
    assert (done.returncode, done.stdout) == (0, "")
    assert done.stderr.startswith("[plugin_hooks] WARNING") and VAR in done.stderr


def _scripts_imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names |= {node.module, *(f"{node.module}.{a.name}" for a in node.names)}
    found: set[str] = set()
    for name in names:
        parts = name.split(".")
        if parts[0] not in ("scripts", "ontheloop"):
            continue
        top = "packages/ontheloop-py/src/" if parts[0] == "ontheloop" else ""
        for end in range(1, len(parts) + 1):
            base = top + "/".join(parts[:end])
            found |= {rel for rel in (f"{base}.py", f"{base}/__init__.py") if (ROOT / rel).is_file()}
    return found


def test_protected_gate_import_closure_is_listed() -> None:
    reached: set[str] = set()
    todo = _scripts_imports(HOOKS / "protected_action_gate.py")
    while todo:
        rel = todo.pop()
        reached.add(rel)
        todo |= _scripts_imports(ROOT / rel) - reached
    contract = yaml.safe_load((ROOT / "docs/contracts/protected-actions.yaml").read_text(encoding="utf-8"))
    assert "packages/ontheloop-py/src/ontheloop/paths/contracts.py" in reached
    assert reached - {*contract["gate"]["modules"], *contract["gate"]["package_modules"]} == set()
