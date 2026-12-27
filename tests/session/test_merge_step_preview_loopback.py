"""rec-6698: premerge previews an acceptance that needs loopback as it runs outside the sandbox."""

from __future__ import annotations

import ast
import shlex
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest

from scripts.backlog_health import probe
from scripts.session import merge_step as ms

STUB = """import socket


def test_stub_answers():
    with socket.create_server(("127.0.0.1", 0)) as stub:
        socket.create_connection(stub.getsockname(), 3).close()
"""


def _repo_and_rows(tmp_path: Path) -> tuple[Path, list[dict[str, str]]]:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_stub.py").write_text(STUB, encoding="utf-8")
    acceptance = f"{sys.executable} -m pytest tests/test_stub.py::test_stub_answers -q"
    return repo, [{"id": "rec-1", "status": "open", "acceptance": acceptance}]


def _raises_loopback(segment: str) -> bool:
    """True for a python -c segment that sets IFF_UP on lo with ioctl SIOCSIFFLAGS."""
    argv = shlex.split(segment)
    if argv[:1] != [sys.executable] or "-c" not in argv[:-1]:
        return False
    for node in ast.walk(ast.parse(argv[argv.index("-c") + 1])):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "ioctl":
            request, payload = node.args[1], node.args[2]
            values = [a.value for a in getattr(payload, "args", []) if isinstance(a, ast.Constant)]
            return isinstance(request, ast.Constant) and request.value == 0x8914 and values[1:] == [b"lo", 1]
    return False


def _sandbox_model(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """A sandbox whose loopback starts down: the pytest segment passes only if an earlier segment raised it."""
    segments = argv[-1].split(" && ")
    command = next((i for i, s in enumerate(segments) if "-m pytest" in s), None)
    passes = command is None or any(_raises_loopback(s) for s in segments[:command])
    return subprocess.CompletedProcess(argv, 0 if passes else 1, "", "")


def test_loopback_node_previews_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, rows = _repo_and_rows(tmp_path)
    modelled = partial(probe.isolation_available, runner=_sandbox_model)
    monkeypatch.setattr(probe, "run_all", partial(probe.run_all, runner=_sandbox_model, isolation_check=modelled))
    assert ms._preview(["rec-1"], repo, "0" * 40, rows, None) is True
    assert "PREVIEW rec-1 holds arm=pass" in capsys.readouterr().out


def test_loopback_node_previews_holds_in_the_real_sandbox(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, rows = _repo_and_rows(tmp_path)
    if not probe.isolation_available(repo):
        pytest.skip("env: unprivileged user/pid namespaces unavailable")
    assert ms._preview(["rec-1"], repo, "0" * 40, rows, None) is True
    assert "PREVIEW rec-1 holds arm=pass" in capsys.readouterr().out
