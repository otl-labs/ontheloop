"""scripts/checks/deps/package_install.py: the clear stop when the ontheloop package is not installed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from scripts.checks.deps import package_install


def test_the_installed_package_passes() -> None:
    package_install.require_package()
    assert package_install.package_installed()


@pytest.mark.parametrize("with_content_folder", [True, False])
def test_a_missing_package_stops_with_the_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], with_content_folder: bool
) -> None:
    if with_content_folder:
        (tmp_path / "ontheloop").mkdir()
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    monkeypatch.delitem(sys.modules, "ontheloop", raising=False)

    with pytest.raises(SystemExit) as stopped:
        package_install.require_package()

    assert stopped.value.code == 1
    message = capsys.readouterr().err
    assert "bash bin/sync-deps.sh" in message
    assert "a set other than uv with scripts/ci/install_python.py, which adds packages/ontheloop-py" in message
    assert "pip install" not in message and "-e packages/ontheloop-py" not in message
