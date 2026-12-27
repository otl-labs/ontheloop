"""Every rec a workflow files carries an acceptance the merge closer can judge, and that rule admits plain commands only."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.ops_portal.acceptance_lint import lint_acceptance_command, registered_probe
from tests.fixtures.workflow_filings import step_filings

NODE = "bin/venv-python -m pytest tests/test_x.py::test_y -q"
CHAIN = "grep -q a scripts/x.py && grep -q b scripts/x.py"
WORKFLOWS = Path(".github/workflows")


@pytest.mark.parametrize("base", [NODE, "bin/venv-python -m scripts.convergence_health --assert-record green"])
@pytest.mark.parametrize(
    "tail", ["\ntrue", " & true", "; true", " | cat", " > f", " $(id)", ' "$(id)"', " `id`", ' "`id`"', " $HOME", " \\\n x"]
)
def test_shell_syntax_is_refused_in_both_shapes(base: str, tail: str) -> None:
    assert lint_acceptance_command(base, closable_for_source="tf_drift")[0]
    ok, message = lint_acceptance_command(base + tail, closable_for_source="tf_drift")
    assert not ok and "not closable" in message, base + tail


@pytest.mark.parametrize("token", ["-h", "-qh", "--h", "--help", "--help=x"])
def test_a_help_flag_is_refused(token: str) -> None:
    for base in (NODE, "bin/venv-python -m scripts.convergence_health --assert-record"):
        assert not lint_acceptance_command(f"{base} {token}", closable_for_source="tf_drift")[0]


def test_plain_quoted_arguments_stay_legal() -> None:
    base = "bin/venv-python -m scripts.convergence_health --assert-record green"
    for tail in (" 'a; b $(c)'", ' "a; b (c)"', " a\\ b", " --reading file.json"):
        assert lint_acceptance_command(base + tail, closable_for_source="tf_drift")[0], tail


def test_the_refusal_says_what_to_write_instead() -> None:
    ok, message = lint_acceptance_command(CHAIN, closable_for_source="planning")
    assert not ok
    for part in ("source 'planning'", "::<test>", "need not exist yet", "none registered", "keep only the pytest command"):
        assert part in message, part
    assert "scripts.convergence_health --assert-record" in lint_acceptance_command(CHAIN, closable_for_source="tf_drift")[1]


def _steps(path: Path) -> list[str]:
    jobs = (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).values()
    return [str(step.get("run") or "") for job in jobs for step in job.get("steps") or []]


def test_every_workflow_filing_is_closable() -> None:
    filings = [(path.name, *f) for path in sorted(WORKFLOWS.glob("*.yml")) for run in _steps(path) for f in step_filings(run)]
    assert {source for _name, source, _value in filings} >= {"tf_drift", "reconcile_starved", "ci_rca"}
    assert sum(source == "tf_drift" for _name, source, _value in filings) == 4
    texts = [path.read_text(encoding="utf-8") for path in WORKFLOWS.glob("*.yml")]
    assert not any("scripts.convergence_health --assert-record" in text for text in texts), "read it with registered_probe"
    for name, source, value in filings:
        ok, message = lint_acceptance_command(value, closable_for_source=source)
        assert ok, f"{name}: {message}"


def test_the_drift_helper_files_the_registered_probe(tmp_path: Path) -> None:
    """Runs the workflow's own file_rec function: the lookup is real and a failed one files nothing."""
    run = next(run for run in _steps(WORKFLOWS / "terraform-drift.yml") if "file_rec() {" in run)
    helper = run[run.index("file_rec() {") :].split("\n}\n", 1)[0] + "\n}\n"
    calls = tmp_path / "calls"
    stub = tmp_path / "python"
    stub.write_text(f'#!/bin/bash\n[ "$1" = -c ] && exec "$REAL" "$@"\nprintf "%s\\n" "$@" > "{calls}"\n', encoding="utf-8")
    stub.chmod(0o755)
    script = f"set -euo pipefail\n{helper}file_rec green --title 'a b'\n".replace(".venv/bin/python", str(stub))
    assert subprocess.run(["bash", "-c", script], env={**os.environ, "REAL": "/bin/false"}, check=False).returncode != 0
    assert not calls.exists()
    subprocess.run(["bash", "-c", script], env={**os.environ, "REAL": sys.executable}, check=True)
    argv = calls.read_text(encoding="utf-8").splitlines()
    assert argv[argv.index("--acceptance") + 1] == f"{registered_probe('tf_drift', '--assert-record')} green"
    assert argv[-2:] == ["--title", "a b"]
