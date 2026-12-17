"""The deploy gate's persona channel reads the pin's location through its path role (rec-6160)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts.ci import deploy_gate as dg
from scripts.paths import PathRoleError, ProjectRootNotFound


def _stub_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dg, "_load_pin", lambda: SimpleNamespace(dockerfile="d/Dockerfile"))


def test_persona_required_follows_the_role(monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.paths as paths

    _stub_pin(monkeypatch)
    monkeypatch.setattr(paths, "role_rel", lambda name, active=None: "config/moved/persona_image.yaml")
    required = dg._persona_required()
    assert "config/moved/persona_image.yaml" in required
    assert "config/persona_image.yaml" not in required


@pytest.mark.parametrize("error", [PathRoleError, ProjectRootNotFound])
def test_persona_required_role_error_is_gate_error(monkeypatch: pytest.MonkeyPatch, error: type[Exception]) -> None:
    import scripts.paths as paths

    _stub_pin(monkeypatch)

    def boom(name: str, active: object = None) -> str:
        raise error("x")

    monkeypatch.setattr(paths, "role_rel", boom)
    with pytest.raises(dg.GateError, match="persona image pin role unreadable"):
        dg._persona_required()
