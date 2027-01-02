"""The telemetry code that shipped code imports ships with it; the scheduled monitor beside it stays in this repository."""

from __future__ import annotations

import subprocess
import sys

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

PACKAGE = "scripts.telemetry_verify"
READERS = ("scripts.telemetry_content", "scripts.telemetry_reads", "scripts.telemetry_usage")
SHIPPED = ("alarms", "compare", "dedupe", "derive", "ledger", "merged_commits", "orphans", "rows", "shape", "stored_ledger")
STAYING = (
    "__main__",
    "derive_usage",
    "joins",
    "monitor",
    "monitor_capacity",
    "monitor_compare",
    "quiet",
    "session_presence",
    "silent_checks",
)


def _bucket(module: str) -> str:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve(f"scripts/telemetry_verify/{module}.py")
    assert row is not None and row.kind == "bucket"
    return row.bucket


@pytest.mark.parametrize("module", ("__init__", *SHIPPED))
def test_the_check_ships(module: str) -> None:
    assert _bucket(module) == "core_engine"


@pytest.mark.parametrize("module", STAYING)
def test_the_monitor_stays(module: str) -> None:
    assert _bucket(module) == "repository_only"


def test_the_two_lists_name_every_module_of_the_package() -> None:
    present = {path.stem for path in (_common.ROOT / "scripts/telemetry_verify").glob("*.py")}
    assert present == {"__init__", *SHIPPED, *STAYING}


def test_no_shipped_code_imports_a_telemetry_module_that_stays_here() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    wanted = {f"{PACKAGE}.{name}" for name in ("compare", "ledger", "rows", "shape", "stored_ledger")}
    assert wanted <= set(side.imports["scripts.telemetry_capture.verify"])
    assert sorted(edge for edge in side.edges if any(name.startswith(PACKAGE) for name in edge)) == []


def _checks_loaded_with(module: str) -> set[str]:
    code = f"import sys, {module}\nprint(*sorted(m.rsplit('.', 1)[1] for m in sys.modules if m.startswith('{PACKAGE}.')))"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=_common.ROOT, check=True)
    return set(done.stdout.split())


def test_the_capture_check_loads_no_module_that_stays_here() -> None:
    loaded = _checks_loaded_with("scripts.telemetry_capture.verify")
    assert "compare" in loaded and loaded <= set(SHIPPED)


def test_the_transcript_and_usage_readers_ship() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert "scripts.telemetry_content" in side.imports["scripts.persona_contracts.findings_read"]
    assert sorted(edge for edge in side.edges if any(name.startswith(READERS) for name in edge)) == []
    loaded = _checks_loaded_with("scripts.telemetry_content")
    assert "merged_commits" in loaded and loaded <= set(SHIPPED)
