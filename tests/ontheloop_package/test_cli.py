"""The otl command in process; tests/release/test_distribution.py runs the installed one."""

from __future__ import annotations

import importlib

import pytest

from tests.fixtures.package_import import package_from_source


def test_otl_prints_its_version_and_its_help(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    with package_from_source():
        cli = importlib.import_module("ontheloop.cli")
        monkeypatch.setattr(cli, "version", lambda name: {"ontheloop": "9.8.7"}[name])
        with pytest.raises(SystemExit) as stop:
            cli.main(["--version"])
        assert (stop.value.code, capsys.readouterr().out) == (0, "otl 9.8.7\n")
        assert cli.main([]) == 0
        assert capsys.readouterr().out.startswith("usage: otl")
