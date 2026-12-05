"""Mirror test of scripts/checks/_range_leg_runner.py (per-file coverage measured from this file only)."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import types
from dataclasses import dataclass
from pathlib import Path

import pytest

from scripts.checks import _range_leg_runner as runner


@dataclass(frozen=True)
class _Decl:
    kind: str
    count: int | None = None
    unit: str | None = None
    reason: str | None = None


def _fake_registry(checks: dict[str, object], declared: dict[str, _Decl] | None = None, sequence: list[str] | None = None):
    state: dict[str, object] = {"decl": None, "detail": None, "name": None}
    mod = types.ModuleType("scripts.checks.registry")

    @contextlib.contextmanager
    def outcome_scope(name: str, kind: str = "check"):
        state["decl"] = state["detail"] = None
        state["name"] = name
        yield

    def resolve(name: str):
        def call(failed: list[str]) -> None:
            state["decl"] = (declared or {}).get(name)
            checks[name](failed)  # type: ignore[operator]

        return call

    def pop_declaration():
        d, state["decl"] = state["decl"], None
        return d

    def pop_failure_detail():
        return ["d1"] if state["name"] == "detail" else None

    mod.outcome_scope = outcome_scope  # type: ignore[attr-defined]
    mod.resolve = resolve  # type: ignore[attr-defined]
    mod.pop_declaration = pop_declaration  # type: ignore[attr-defined]
    mod.pop_failure_detail = pop_failure_detail  # type: ignore[attr-defined]
    mod.full_sequence = lambda: [types.SimpleNamespace(name=n, kind="check") for n in (sequence or list(checks))]  # type: ignore[attr-defined]
    return mod


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, registry: object, names: list[str]) -> dict:
    monkeypatch.setitem(sys.modules, "scripts.checks.registry", registry)
    out = tmp_path / "out.json"
    assert runner.main(["--out", str(out), "--sha8", "abc12345", *names]) == 0
    return json.loads(out.read_text(encoding="utf-8"))


def test_runner_uses_commit_code_and_continues_after_raise(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(failed: list[str]) -> None:
        raise ValueError("kaput")

    def red(failed: list[str]) -> None:
        failed.append("red label")

    reg = _fake_registry({"boom": boom, "red": red, "detail": lambda f: None}, {"red": _Decl("examined", 2, "files")})
    result = _run(monkeypatch, tmp_path, reg, ["boom", "red", "detail"])
    assert result["boom"]["failed"] == ["raised: ValueError: kaput"]
    assert result["red"] == {
        "failed": ["red label"],
        "declaration": {"kind": "examined", "count": 2, "unit": "files", "reason": None},
        "failure_detail": None,
    }
    assert result["detail"]["failure_detail"] == ["d1"]


def test_unregistered_name_is_a_skip_declaration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    reg = _fake_registry({"here": lambda f: None}, sequence=["here"])
    result = _run(monkeypatch, tmp_path, reg, ["here", "gone"])
    assert result["gone"] == {
        "failed": [],
        "declaration": {"kind": "skipped", "count": None, "unit": None, "reason": "not registered at abc12345"},
        "failure_detail": None,
    }
    assert result["here"]["declaration"] is None


def test_registry_missing_an_api_writes_one_setup_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    result = _run(monkeypatch, tmp_path, types.ModuleType("scripts.checks.registry"), ["x"])
    assert list(result) == ["__setup_error__"] and "lacks" in result["__setup_error__"]


def test_import_failure_writes_setup_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "scripts.checks.registry", None)
    out = tmp_path / "out.json"
    assert runner.main(["--out", str(out), "--sha8", "a", "x"]) == 0
    assert "__setup_error__" in json.loads(out.read_text(encoding="utf-8"))


def test_runs_as_a_script_against_the_tree_on_pythonpath(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / "scripts" / "checks").mkdir(parents=True)
    (tree / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (tree / "scripts" / "checks" / "__init__.py").write_text("", encoding="utf-8")
    (tree / "scripts" / "checks" / "registry.py").write_text(
        "import contextlib\n"
        "class S:\n    name='c'; kind='check'\n"
        "def full_sequence(): return [S()]\n"
        "def resolve(n): return lambda failed: failed.append('from tree')\n"
        "@contextlib.contextmanager\n"
        "def outcome_scope(n, kind='check'): yield\n"
        "def pop_declaration(): return None\n"
        "def pop_failure_detail(): return None\n",
        encoding="utf-8",
    )
    out = tmp_path / "o.json"
    env = {**os.environ, "PYTHONPATH": str(tree)}
    done = subprocess.run(
        [sys.executable, str(Path(runner.__file__)), "--out", str(out), "--sha8", "s", "c"],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["c"]["failed"] == ["from tree"]
