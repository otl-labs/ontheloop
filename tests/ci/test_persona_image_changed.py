"""Mirror test for scripts/ci/persona_image_changed.py and the two pr-validate steps that use it."""

from __future__ import annotations

import ast
import importlib.util
import re
import subprocess
from pathlib import Path
from types import ModuleType

import pytest
import yaml

import tests.persona_hosts.conformance_suite  # noqa: F401  (a suite edit selects this guard)
from scripts.paths import PathRoleError, ProjectRootNotFound, role

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("persona_image_changed", ROOT / "scripts/ci/persona_image_changed.py")
assert _SPEC is not None and _SPEC.loader is not None
script: ModuleType = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

_PIN = yaml.safe_dump(
    {
        "image": "x/y",
        "digest": None,
        "source_commit": None,
        "build": {"dockerfile": "d/Dockerfile", "files": ["d/Dockerfile", "d/req.txt"], "copy": ["a.py", "pkg/"]},
        "consumers": {"fargate": {"status": "pending", "owning_item": "T4.15:c12"}},
    }
)


def _repo(tmp_path: Path, pin: str | None = _PIN, files: dict[str, str] | None = None) -> tuple[Path, str]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        ).stdout.strip()  # fmt: skip

    git("init", "-q")
    (tmp_path / "config").mkdir()
    if pin is not None:
        (tmp_path / "config/persona_image.yaml").write_text(pin, encoding="utf-8")
    (tmp_path / "README.md").write_text("x\n", encoding="utf-8")
    for rel, text in (files or {}).items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    return tmp_path, git("rev-parse", "HEAD")


def _commit(root: Path) -> None:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "c"], cwd=root, check=True
    )


def _change(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed\n", encoding="utf-8")
    _commit(root)


@pytest.mark.parametrize(
    "rel",
    [
        "d/Dockerfile", "d/req.txt", "a.py", "pkg/inner/x.py", "config/persona_image.yaml",
        "scripts/ci/persona_image_changed.py", "src/persona_hosts/x.py", "tests/persona_hosts/y.py",
        "tests/fixtures/persona_backends/z.txt", "src/turn_capture/host_run.py", "scripts/personas/telemetry_rows.py",
    ],
)  # fmt: skip
def test_each_input_and_extra_path_triggers(tmp_path: Path, rel: str) -> None:
    root, base = _repo(tmp_path)
    _change(root, rel)
    assert script.decide(root, base)[0] is True


def test_renamed_input_still_triggers(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, files={"a.py": "x\n"})
    (root / "moved").mkdir()
    subprocess.run(["git", "mv", "a.py", "moved/a.py"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "mv"], cwd=root, check=True
    )
    assert script.decide(root, base)[0] is True


def _suite_direct_inputs() -> list[str]:
    """Imports, -m module strings and existing data-path literals of the suite. Literals that resolve to no file
    (dotted names without a module, absolute paths, multi-line text, bare words) are skipped."""
    tree = ast.parse((ROOT / "tests/persona_hosts/conformance_suite.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    paths: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
            modules.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if re.fullmatch(r"(src|scripts|tests)(\.\w+)+", value):
                modules.add(value)
            elif "/" in value and not value.startswith("/") and "\n" not in value:
                try:
                    if (ROOT / value).is_file():
                        paths.add(value)
                except OSError:
                    pass
    found = set(paths)
    for mod in modules:
        if not re.match(r"(src|scripts|tests)(\.|$)", mod):
            continue
        base = mod.replace(".", "/")
        for cand in (f"{base}.py", f"{base}/__init__.py"):
            if (ROOT / cand).is_file():
                found.add(cand)
    return sorted(found)


def test_conformance_suite_direct_inputs_trigger_the_step() -> None:
    inputs = script.parse_inputs(role("persona_image").read_text(encoding="utf-8")) + [script.pin_rel(), *script.EXTRA]
    found = _suite_direct_inputs()
    assert found
    uncovered = [p for p in found if script.touches([p], inputs) is None]
    assert not uncovered, f"suite inputs that do not trigger the conformance step: {uncovered}"


def test_unrelated_path_skips_with_reason(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)
    _change(root, "docs/other.md")
    assert script.decide(root, base) == (False, "no persona image input changed")


def test_unreadable_pin_fails_closed(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, pin=None)
    assert script.decide(root, base)[0] is True


def test_git_failure_fails_closed(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path)
    assert script.decide(root, "0" * 40)[0] is True


def test_line_parser_matches_yaml_safe_load_on_the_live_pin() -> None:
    text = role("persona_image").read_text(encoding="utf-8")
    build = yaml.safe_load(text)["build"]
    assert script.parse_inputs(text) == build["files"] + build["copy"]


def test_pin_follows_the_role(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, base = _repo(tmp_path, pin=None, files={"config/moved/persona_image.yaml": _PIN})
    monkeypatch.setattr(script, "role_rel", lambda name, paths=None: "config/moved/persona_image.yaml")
    assert script.pin_rel() == "config/moved/persona_image.yaml"
    (root / "config/moved/persona_image.yaml").write_text(_PIN + "# edit\n", encoding="utf-8")
    _commit(root)
    assert script.decide(root, base) == (True, "changed config/moved/persona_image.yaml")
    (tmp_path / "other").mkdir()
    root, base = _repo(tmp_path / "other", pin=None, files={"config/moved/persona_image.yaml": _PIN})
    _change(root, "docs/other.md")
    assert script.decide(root, base) == (False, "no persona image input changed")


@pytest.mark.parametrize("error", [PathRoleError, ProjectRootNotFound])
def test_pin_role_error_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]) -> None:
    root, base = _repo(tmp_path)

    def boom(name: str, paths: object = None) -> str:
        raise error("x")

    monkeypatch.setattr(script, "role_rel", boom)
    assert script.decide(root, base) == (True, f"error: {error.__name__}")


def test_main_writes_github_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(script, "decide", lambda root, base: (False, "none"))
    assert script.main(["--base", "abc"]) == 0
    assert out.read_text() == "run=false\n"
    assert "PERSONA-IMAGE-CONFORMANCE run=false reason=none" in capsys.readouterr().out


def test_ci_step_shape() -> None:
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["pr-validate"]
    steps = job["steps"]
    names = [s.get("name", "") for s in steps]
    fast = next(i for i, n in enumerate(names) if n.startswith("Validate fast tier"))
    decide_i = names.index("Persona image inputs changed?")
    suite_i = names.index("Persona image conformance (local_container suite)")
    pin_i = names.index("Persona image pin verification")
    assert fast < decide_i < suite_i < pin_i < names.index("Upload affected-set selection manifest") == len(steps) - 1
    for step in (steps[decide_i], steps[suite_i]):
        assert "continue-on-error" not in step
    suite = steps[suite_i]
    assert suite["if"] == f"steps.{steps[decide_i]['id']}.outputs.run == 'true'"
    assert "no:randomly" not in suite["run"]
    assert "run_persona" not in suite["run"] and "persona_compute_host" not in suite["run"]
    assert "env" not in suite
    assert steps[decide_i]["run"].startswith("python -m scripts.ci.persona_image_changed --base ")
    assert "python3 -I" not in steps[decide_i]["run"]
    assert job["timeout-minutes"] == 50
