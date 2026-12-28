"""Live proof that every local persona run reaches the telemetry writer (rec-6092). Named outside test_*.py: never collected.

Usage: python -m tests.persona_hosts.local_capture_proof
Registers the fixed ref synthetic:local-capture, starts the stub provider and the docker shim, and launches three runs through
scripts.personas.local_run as subprocesses: a small one, one whose tool result spills to the blob store, and one with its
HTTPS route cut, which must exit 5 with its result on disk and is then re-sent. Its own list of launched runs is the
outside count: --check must read all three back.
Costs no model call. Prints run ids, counts, exit codes and fixed tokens only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from scripts.telemetry_capture.transport import MAX_TIMEOUT_S, Budget, make_client
from tests.persona_hosts.conformance_suite import _base_url_variable, _key_variable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REF = "synthetic:local-capture"
SMALL = HERE / "fixtures/input_blocking.json"
WRAPPER = [sys.executable, "-m", "scripts.personas.local_run"]


def run_argv(source: Path, out: Path) -> list[str]:
    return [
        "--image", "sha256:" + "0" * 64, "--persona", "canary_persona", "--input", str(source), "--out", str(out),
        "--project-ref", REF, "--agent", "canary-persona", "--key-variable", _key_variable(),
        "--base-url-variable", _base_url_variable(), "--timeout", "120",
    ]  # fmt: skip


@contextmanager
def stub_host(work: Path) -> Iterator[dict[str, str]]:
    """The variables that point a run at the stub provider and the docker shim, for as long as the provider is up."""
    docker = work / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "docker_shim.py"}" "$@"\n', encoding="utf-8")
    docker.chmod(0o755)
    stub = subprocess.Popen(
        [sys.executable, "-u", str(HERE / "stub_provider.py"), "0"], stdout=subprocess.PIPE, text=True, encoding="utf-8"
    )
    try:
        assert stub.stdout is not None
        port = stub.stdout.readline().split()[1]
        yield {
            "PATH": f"{docker.parent}{os.pathsep}{os.environ['PATH']}",
            _key_variable(): "dummy-proof-key-0000",
            _base_url_variable(): f"http://127.0.0.1:{port}",
        }
    finally:
        stub.terminate()
        stub.wait(timeout=10)


def _wrapper(env: dict[str, str], *argv: str) -> int:
    return subprocess.run([*WRAPPER, *argv], cwd=ROOT, env=env, timeout=400, check=False).returncode


def _register() -> None:
    client = make_client(os.environ, None, Budget.start(MAX_TIMEOUT_S))
    for payload in (
        {"action": "register_tenant"},
        {"action": "register_project", "project_ref": REF, "name": "local capture"},
    ):
        status, body = client.invoke(payload)
        if status != 200 or not isinstance(body, dict) or body.get("ok") is not True:
            raise SystemExit(f"LOCAL_CAPTURE_PROOF FAIL {payload['action']} status={status}")


def main() -> int:
    _register()
    with tempfile.TemporaryDirectory(prefix="local-capture-") as tmp, stub_host(Path(tmp)) as host:
        env = {k: v for k, v in os.environ.items() if k not in ("OTL_TURN_CAPTURE", "GITHUB_ACTIONS")} | host
        cut = {**env, "HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}
        large = Path(tmp) / "large.json"
        body = json.loads(SMALL.read_text(encoding="utf-8"))
        large.write_text(json.dumps({**body, "notes": body["notes"] + "\nplain filler line" * 8000}), encoding="utf-8")
        outs = [Path(tmp) / name for name in ("small", "large", "cut")]
        launches = zip(outs, (SMALL, large, SMALL), (env, env, cut), strict=True)
        codes = [_wrapper(environ, *run_argv(source, out)) for out, source, environ in launches]
        spilled = (outs[1] / "delivery_status.txt").read_text(encoding="utf-8").strip().endswith("blobs=1")
        kept = (outs[2] / "result.json").is_file()
        missing = _wrapper(env, "--check", *map(str, outs))
        resend = _wrapper(env, "--resend", str(outs[2]))
        final = _wrapper(env, "--check", *map(str, outs))
    print(f"launched=3 codes={codes} blob_spilled={spilled} result_kept={kept}")
    print(f"check_before_resend={missing} resend={resend} check_after={final}")
    ok = codes == [0, 0, 5] and spilled and kept and (missing, resend, final) == (5, 0, 0)
    print("LOCAL_CAPTURE_PROOF " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
