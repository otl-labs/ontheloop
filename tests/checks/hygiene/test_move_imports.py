"""The import rewrite reads what the ban reads, changes nothing twice and reports what it leaves (rec-7811)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ontheloop.paths import use_project
from scripts.checks.hygiene import _moved_imports, move_imports
from tests.fixtures.project_root import make_fixture_project

_BEFORE = """import scripts.gone.sub
from scripts import gone
from scripts.gone import a

b = scripts.gone.sub.b
patch("scripts.gone.a", 'scripts.gone')
c = "scripts/gone/x.py"
"""
_AFTER = """import ontheloop.gone.sub
from ontheloop import gone
from ontheloop.gone import a

b = ontheloop.gone.sub.b
patch("ontheloop.gone.a", "ontheloop.gone")
c = "scripts/gone/x.py"
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    move = _moved_imports.Move("scripts/gone", "ontheloop.gone", "2030-01-01", "test_gone_alias.py")
    for module in (_moved_imports, move_imports):
        monkeypatch.setattr(module, "MOVES", (move,))
    root = make_fixture_project(tmp_path)
    files = {
        "scripts/a.py": _BEFORE,
        "scripts/left.py": "from scripts import gone, other\n",
        "scripts/clean.py": "x  =  1\n",
        "tests/test_gone_alias.py": "import scripts.gone\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


def test_rewrites_a_folder_once_and_names_what_is_left(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with use_project(project):
        assert move_imports.main(["--check", "scripts/a.py"]) == 1
        assert (project / "scripts/a.py").read_text(encoding="utf-8") == _BEFORE
        capsys.readouterr()
        assert move_imports.main(["scripts", "tests"]) == 1
        assert capsys.readouterr().out == "scripts/left.py:1\n1 files rewritten, 1 uses of an old name left in 1 files\n"
        assert sorted((project / "scripts/a.py").read_text(encoding="utf-8").split()) == sorted(_AFTER.split())
        assert (project / "scripts/clean.py").read_text(encoding="utf-8") == "x  =  1\n"
        assert (project / "tests/test_gone_alias.py").read_text(encoding="utf-8") == "import scripts.gone\n"
        assert move_imports.main(["scripts/a.py"]) == 0
        assert capsys.readouterr().out.startswith("0 files rewritten, 0 uses")


def test_without_a_path_it_prints_its_use(capsys: pytest.CaptureFixture[str]) -> None:
    assert move_imports.main([]) == 2 and "PATH..." in capsys.readouterr().out
