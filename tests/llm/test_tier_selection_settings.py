"""The capability class settings reach every reader through scripts.settings (rec-6306, T4.40 c33)."""

from __future__ import annotations

import copy
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.llm import litellm_cold_start, litellm_transport, tier_selection
from scripts.paths import resolve
from scripts.personas.dual_run import count, registration
from scripts.settings import load as load_settings
from scripts.settings.schema import load_schema
from tests.fixtures import litellm_capture as cap
from tests.persona_hosts import docker_shim

ROOT = Path(__file__).resolve().parents[2]
CLASSES = "project.capability_class.classes"


def _set(root: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    """Write both settings, mutated, into root's settings file; the registry defaults stay as they are."""
    current = tier_selection.load_capability(root)
    block = copy.deepcopy({"members": dict(current.members), "classes": dict(current.classes)})
    mutate(block)
    path = resolve(root, release_root=root).project_file
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    body.setdefault("project", {})["capability_class"] = block
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")


def _lower_the_class(block: dict[str, Any]) -> None:
    block["classes"][block["members"][cap.PERSONA]]["primary"]["effort"] = "low"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    cap.reset(monkeypatch)
    cap.set_keys(monkeypatch)


def test_capability_classes_read_through_loader(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = cap.contracts_copy(tmp_path)
    assert cap.selection(root=root).effort == "high"
    _set(root, _lower_the_class)
    assert cap.selection(root=root).effort == "low"

    with cap.capture([cap.deepseek_body()]) as seen:
        litellm_transport.complete(cap.PERSONA, [{"role": "user", "content": "hi"}], max_tokens=10, root=root)
    assert seen.requests[0].body["reasoning_effort"] == "low"
    assert tier_selection.main(["--check", "--root", str(root)]) == 0
    assert re.search(rf"^{cap.PERSONA} primary .* effort=low ", capsys.readouterr().out, re.M)


def test_an_undecodable_settings_file_refuses_by_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = cap.contracts_copy(tmp_path)
    path = resolve(root, release_root=root).project_file
    path.write_bytes(path.read_bytes() + b"# caf\xe9\n")
    with pytest.raises(
        tier_selection.TierSelectionError, match=re.escape(f"{path.name}: cannot be read (UnicodeDecodeError)")
    ):
        tier_selection.load_capability(root)
    assert tier_selection.main(["--check", "--root", str(root)]) == 1
    assert f"{path.name}: cannot be read" in capsys.readouterr().out


def test_cold_start_reads_the_settings_file(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    before = litellm_cold_start._resolve("primary", "on_the_loop", root)

    def lower_all(block: dict[str, Any]) -> None:
        for entry in block["classes"].values():
            entry["primary"]["effort"] = "low" if before.effort != "low" else "high"

    _set(root, lower_all)
    assert litellm_cold_start._resolve("primary", "on_the_loop", root).effort != before.effort


def test_the_image_layout_reads_its_own_settings_file(tmp_path: Path) -> None:
    layout = tmp_path / "rootfs"
    layout.mkdir()
    docker_shim.build_layout(layout)
    app = layout / "app"
    _set(app, _lower_the_class)
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); from scripts.llm import tier_selection as t; "
        "c = t.load_capability(); print(c.classes[c.members[sys.argv[2]]]['primary']['effort'])"
    )
    argv = [sys.executable, "-I", "-c", code, str(app), cap.PERSONA]
    done = subprocess.run(argv, cwd=app, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert (done.returncode, done.stdout.strip()) == (0, "low"), done.stderr


def test_the_key_smoke_reads_its_own_checkout_from_any_folder(tmp_path: Path) -> None:
    """The verdict workflow's key smoke runs main's checkout with python -I from a work folder outside every project."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); from scripts.llm import litellm_cold_start as c; "
        "s = c._resolve('primary', 'on_the_loop', None); print(s.model, s.thinking, s.effort)"
    )
    env = {name: value for name, value in os.environ.items() if name != "OTL_PROJECT_ROOT"}
    argv = [sys.executable, "-I", "-c", code, str(ROOT)]
    done = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    want = litellm_cold_start._resolve("primary", "on_the_loop", ROOT)
    assert (done.returncode, done.stdout.split()) == (0, [want.model, str(want.thinking), str(want.effort)]), done.stderr


def test_a_read_at_a_commit_still_resolves_the_built_in_defaults() -> None:
    chosen = cap.selection("plan_critic", root=ROOT)
    git = registration.make_git(ROOT)
    assert count.selection_at(git, "HEAD", "plan_critic") == f"{chosen.thinking}/{chosen.effort}"


def _consult_command() -> str:
    text = (ROOT / "ontheloop/guidance/skills/consult.md").read_text(encoding="utf-8")
    return next(c for c in re.findall(r"`(bin/venv-python -c [^`]+)`", text) if CLASSES in c)


def test_the_consult_skill_command_prints_the_loaded_model() -> None:
    command = _consult_command()
    assert "scripts.settings" in command
    done = subprocess.run(["bash", "-c", command], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    model = tier_selection.load_capability(ROOT).classes["consult"]["claude_code_model"]
    assert done.stdout.split() == [model, load_settings(ROOT, schema=load_schema(ROOT)).get(CLASSES).layer]


def _clone_file(root: Path, body: dict[str, Any]) -> Path:
    path = resolve(root, release_root=root).runtime_root / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"schema_version": 1, **body}, sort_keys=False), encoding="utf-8")
    return path


@pytest.mark.parametrize("name", ["members", "classes"])
def test_a_clone_file_class_override_is_refused_or_fingerprinted(
    tmp_path: Path, name: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    root = cap.contracts_copy(tmp_path)
    clone = _clone_file(root, {})
    built_in = tier_selection.load_capability(root)
    assert tier_selection.main(["--check", "--root", str(root)]) == 0
    assert f"project.capability_class.{name} from built_in_default (registry)\n" in capsys.readouterr().out
    assert not caplog.records

    value = copy.deepcopy(dict(getattr(built_in, name)))
    if name == "classes":
        value[built_in.members[cap.PERSONA]]["primary"]["effort"] = "low"
    else:
        value[cap.PERSONA] = built_in.members["decision_scout"]
    _clone_file(root, {"project": {"capability_class": {name: value}}})
    assert cap.selection(root=root).effort == "low" != built_in.classes[built_in.members[cap.PERSONA]]["primary"]["effort"]
    assert f"project.capability_class.{name} comes from this clone's {clone}" in caplog.text
    other = {"members": "classes", "classes": "members"}[name]
    assert f"project.capability_class.{other} comes from" not in caplog.text
    assert tier_selection.main(["--check", "--root", str(root)]) == 0
    assert f"project.capability_class.{name} from clone_file ({clone})\n" in capsys.readouterr().out


def test_the_consult_skill_command_names_the_clone_file_layer(tmp_path: Path) -> None:
    root = cap.contracts_copy(tmp_path)
    classes = copy.deepcopy(dict(tier_selection.load_capability(root).classes))
    classes["consult"]["claude_code_model"] = "haiku"
    _clone_file(root, {"project": {"capability_class": {"classes": classes}}})
    env = {**os.environ, "OTL_PROJECT_ROOT": str(root)}
    done = subprocess.run(
        ["bash", "-c", _consult_command()], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["haiku", "clone_file"]
