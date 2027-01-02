"""An installed ontheloop finds a project and its files with no checkout of this repository in reach (rec-7811)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts.release import distribution

_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import ontheloop.paths as paths
found = paths.current()
print(paths.__file__, found.project_root, found.runtime_root, paths.role("decisions"), paths.contract("ports.yaml"), sep="|")
try:
    paths.contract_schema("ports.yaml")
except paths.ReleaseFilesNotInstalled:
    print("no release files")
print([name for name in sys.modules if name.split(".")[0] in ("scripts", "src")])
"""


def test_an_installed_wheel_resolves_a_fixture_project(tmp_path: Path) -> None:
    wheel, _ = distribution.build(tmp_path / "dist")
    installed, project = tmp_path / "installed", (tmp_path / "adopter").resolve()
    pip = [sys.executable, "-m", "pip", "install", "-q", "--no-index", "--no-deps", "--target", str(installed), str(wheel)]
    subprocess.run(pip, check=True, capture_output=True)
    (project / "ontheloop").mkdir(parents=True)
    (project / "ontheloop/project.yaml").write_text("schema_version: 1\n", encoding="utf-8")

    probe = [sys.executable, "-I", "-c", _PROBE, str(installed)]
    out = subprocess.run(probe, cwd=project / "ontheloop", env={}, capture_output=True, text=True, encoding="utf-8")

    assert out.returncode == 0, out.stderr
    places = (
        installed / "ontheloop/paths/__init__.py",
        project,
        project / "ontheloop/.local",
        project / "docs/DECISIONS.md",
        project / "docs/contracts/ports.yaml",
    )
    assert out.stdout.splitlines() == ["|".join(map(str, places)), "no release files", "[]"]
