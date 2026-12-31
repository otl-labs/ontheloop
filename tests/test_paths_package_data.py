"""Acceptance for rec-6813: ontheloop.paths reads its files and role tables as package data, with no repository checkout."""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import ontheloop.paths as paths
from ontheloop.paths import roots
assert roots.__file__.startswith(sys.argv[1]), roots.__file__
found = paths.current()
print(found.project_root, found.source, paths.role("plans"), paths.role("widgets"), sep="|")
assert not [name for name in sys.modules if name.split('.')[0] in ('scripts', 'src')]
"""


def _archive(target: Path, *, data: bool) -> Path:
    """The package alone, as an installer would lay it out; without its YAML when data is False."""
    with zipfile.ZipFile(target, "w") as archive:
        archive.write(REPO / "packages/ontheloop-py/src/ontheloop/__init__.py", "ontheloop/__init__.py")
        for source in sorted((REPO / "packages/ontheloop-py/src/ontheloop/paths").iterdir()):
            if source.suffix == ".py" or (data and source.suffix == ".yaml"):
                archive.write(source, f"ontheloop/paths/{source.name}")
    return target


def _project(root: Path) -> Path:
    settings = root / "ontheloop/project.yaml"
    (root / "ontheloop/paths").mkdir(parents=True)
    settings.write_text("schema_version: 1\n", encoding="utf-8")
    (root / "ontheloop/paths/roles.yaml").write_text(
        "roles:\n  widgets: {root: instance, path: widgets/list.yaml, required: false}\n", encoding="utf-8"
    )
    return root


def _run(archive: Path, project: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", _PROBE, str(archive)],
        cwd=project,
        env={},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_resolver_loads_its_tables_without_a_repository_checkout(tmp_path: Path) -> None:
    project = _project(tmp_path / "adopter").resolve()
    out = _run(_archive(tmp_path / "with.zip", data=True), project)
    assert out.returncode == 0, out.stderr
    expected = (project, "marker", project / "docs/plans", project / "ontheloop/widgets/list.yaml")
    assert out.stdout.strip() == "|".join(map(str, expected))


def test_a_package_without_its_tables_fails_loudly(tmp_path: Path) -> None:
    out = _run(_archive(tmp_path / "without.zip", data=False), _project(tmp_path / "adopter"))
    assert out.returncode != 0 and "ProjectRootNotFound" in out.stderr and "files.yaml" in out.stderr


def test_shipped_tables_name_nothing_of_this_repository_only() -> None:
    shipped = yaml.safe_load((REPO / "packages/ontheloop-py/src/ontheloop/paths/roles.yaml").read_text(encoding="utf-8"))[
        "roles"
    ]
    own = yaml.safe_load((REPO / "ontheloop/paths/roles.yaml").read_text(encoding="utf-8"))["roles"]
    assert shipped and own and not set(shipped) & set(own)
    assert not {name for name, row in own.items() if row["root"] == "release"}
