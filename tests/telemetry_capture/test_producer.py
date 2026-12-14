"""The fingerprint seam names the field_semantics role file for verify_due's stdlib-only fingerprint."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.paths import PathRoleError, ProjectRootNotFound, role
from scripts.telemetry_capture import producer, verify_due

_BLOCK = "ops_tables:\n  telemetry_sessions:\n    columns:\n      event_kind:\n        role: {role}\n"


@pytest.fixture(autouse=True)
def _fresh_cache():
    verify_due.producer_fingerprint.cache_clear()
    yield
    verify_due.producer_fingerprint.cache_clear()


def test_fingerprint_reads_the_role(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert producer.fingerprint() == verify_due.producer_fingerprint(role("field_semantics"))
    schema = tmp_path / "fs.yaml"
    monkeypatch.setattr("scripts.paths.role", lambda name, paths: schema)
    schema.write_text(_BLOCK.format(role="input"), encoding="utf-8")
    first = producer.fingerprint()
    verify_due.producer_fingerprint.cache_clear()
    schema.write_text(_BLOCK.format(role="derived"), encoding="utf-8")
    assert producer.fingerprint() != first


@pytest.mark.parametrize("error", [ProjectRootNotFound("no root"), PathRoleError("bad role")])
def test_resolver_error_propagates(error: Exception, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(name: str, paths: object) -> Path:
        raise error

    monkeypatch.setattr("scripts.paths.role", boom)
    with pytest.raises(type(error)):
        producer.fingerprint()
