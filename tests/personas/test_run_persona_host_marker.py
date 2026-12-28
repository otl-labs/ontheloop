"""scripts/run_persona.py starts only where a persona host marks the environment (rec-6485, Decision 305 cl.1)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import run_persona
from tests.persona_backends import fakes
from tests.persona_hosts import docker_shim

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("marker", [None, ""])
def test_refuses_without_a_host_marker(tmp_path: Path, marker: str | None) -> None:
    payload = tmp_path / "in.json"
    payload.write_text(json.dumps(fakes.good_input()), encoding="utf-8")
    events = tmp_path / "events.json"
    env = {k: v for k, v in os.environ.items() if k != run_persona.HOST_MARKER}
    if marker is not None:
        env[run_persona.HOST_MARKER] = marker
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/run_persona.py"), "--contract", str(fakes.FIXTURE),
         "--input", str(payload), "--events", str(events)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, env=env, cwd=tmp_path,
    )  # fmt: skip
    assert (proc.returncode, proc.stdout) == (2, "")
    assert proc.stderr.startswith("refused: no persona host") and "scripts.personas.local_run" in proc.stderr
    assert not events.exists()


def test_the_image_sets_the_marker_the_script_reads(tmp_path: Path) -> None:
    env, _, _ = docker_shim.build_layout(tmp_path)
    assert env.get(run_persona.HOST_MARKER)
