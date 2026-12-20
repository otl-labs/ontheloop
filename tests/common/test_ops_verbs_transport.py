"""src/common/ops_verbs_transport.py (rec-6302): the packaging guard, error forms and the per-process cache."""

from __future__ import annotations

import builtins
import sys
from pathlib import Path
from typing import Any

import pytest

import src.common.ops_verbs_transport as ovt
from scripts.paths import ProjectRootNotFound


def _project(tmp_path: Path, clone: str | None = None) -> Path:
    (tmp_path / "ontheloop" / ".local").mkdir(parents=True)
    (tmp_path / "ontheloop" / "project.yaml").write_text("schema_version: 1\n", encoding="utf-8")
    if clone is not None:
        (tmp_path / "ontheloop" / ".local" / "config.yaml").write_text(
            f"schema_version: 1\nports:\n  ops_verbs:\n    function_url:\n      transport: {clone}\n", encoding="utf-8"
        )
    return tmp_path


def test_a_bundle_without_the_loader_reads_no_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "scripts.settings", None)
    assert ovt.api_transport({ovt.TRANSPORT_ENV: "execute_api"}) is False


def test_other_import_errors_propagate(monkeypatch: pytest.MonkeyPatch) -> None:
    real = builtins.__import__

    def _imp(name: str, *a: Any, **k: Any) -> Any:
        if name == "scripts.settings":
            raise ModuleNotFoundError("No module named 'yaml'", name="yaml")
        return real(name, *a, **k)

    monkeypatch.delitem(sys.modules, "scripts.settings", raising=False)
    monkeypatch.setattr(builtins, "__import__", _imp)
    with pytest.raises(ModuleNotFoundError, match="yaml"):
        ovt.api_transport({})


def test_unknown_transport_value_raises_value_error(tmp_path: Path) -> None:
    root = _project(tmp_path)
    with pytest.raises(ValueError, match=ovt.TRANSPORT_ENV):
        ovt.api_transport({ovt.TRANSPORT_ENV: "carrier_pigeon"}, root=root)
    with pytest.raises(ValueError, match=ovt.TRANSPORT_ENV):
        ovt.api_transport({}, root=_project(tmp_path / "b", "carrier_pigeon"))


def test_missing_project_root_fails_loud(tmp_path: Path) -> None:
    with pytest.raises(ProjectRootNotFound):
        ovt.api_transport({}, root=tmp_path)


def test_cache_keys_on_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ovt, "_CACHE", {})
    answers = iter([True, False])
    monkeypatch.setattr(ovt, "_resolve", lambda env, root: next(answers))
    monkeypatch.setenv(ovt.TRANSPORT_ENV, "execute_api")
    assert ovt.api_transport() is True and ovt.api_transport() is True
    monkeypatch.setenv(ovt.TRANSPORT_ENV, "function_url")
    assert ovt.api_transport() is False


def test_the_resolved_setting_selects_the_route(tmp_path: Path) -> None:
    assert ovt.api_transport({}, root=_project(tmp_path / "a", "execute_api")) is True
    assert ovt.api_transport({}, root=_project(tmp_path / "b")) is False
    assert ovt.api_transport({ovt.TRANSPORT_ENV: "execute_api"}, root=_project(tmp_path / "c")) is True
