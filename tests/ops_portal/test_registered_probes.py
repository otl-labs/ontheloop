"""Mirror home for scripts/ops_portal/registered_probes.py: the matcher the close gate and the write lint share."""

from __future__ import annotations

from scripts.ops_portal import acceptance_lint, registered_probes
from scripts.ops_portal.rec_write_guidance import load_source_registry
from scripts.ops_portal.registered_probes import pytest_in_command_position, starts_with_registered_probe


def test_starts_with_registered_probe_needs_its_own_source() -> None:
    entries = {e["canonical_id"]: e["acceptance_probes"] for e in load_source_registry() if e.get("acceptance_probes")}
    assert len(entries) > 1
    for source, probes in entries.items():
        for probe in probes:
            assert starts_with_registered_probe(f"{probe} --trailing", source), source
            assert not starts_with_registered_probe(f"{probe} && true", source), source
            for other, others_probes in entries.items():
                if probe not in others_probes:
                    assert not starts_with_registered_probe(probe, other), (source, other)


def test_acceptance_lint_keeps_the_moved_names() -> None:
    for name in (
        "ASSERT_FLAG_RE",
        "CONTROL_OPERATORS",
        "_registered_probes",
        "control_segments",
        "probe_assert_tokens",
        "pytest_in_command_position",
        "registered_probe",
        "registered_probe_error",
        "starts_with_registered_probe",
    ):
        assert getattr(acceptance_lint, name) is getattr(registered_probes, name), name


def test_only_a_segment_led_by_pytest_is_a_pytest_command() -> None:
    node = "tests/x.py::test_y"
    for cmd in ("pytest", ".venv/bin/pytest", "python -m pytest", "python3.12 -m pytest", "bin/venv-python -m pytest"):
        assert pytest_in_command_position([*cmd.split(), node]), cmd
    for cmd in ("echo pytest", "grep -q pytest", "FOO=1 pytest", "timeout 60 pytest", "uv run pytest", "python3 x.py pytest"):
        assert not pytest_in_command_position([*cmd.split(), node]), cmd
    assert not pytest_in_command_position([])
