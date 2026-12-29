"""Build the ontheloop wheel and sdist, and compare what they hold with what is tracked and may ship (Decision 292).

build() works on a copy of the files git knows, so a build never writes into the tree and an ignored file never gets in.
content_problems() then reads both archives: nothing but the tracked package, none of it missing or changed, every file
in a bucket that ships, and a data file only with its own release_schema_defaults row, because the package folder's
default row would otherwise let any contract or config file copied into it ship as code.
"""

from __future__ import annotations

import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from scripts.checks import _common
from scripts.checks.contracts import release_table

BUILD_ROOT = "packages/ontheloop-py/"
SOURCE = BUILD_ROOT + "src/"
TYPE_MARKER = "py.typed"
_DATA_BUCKET = "release_schema_defaults"
# What setuptools writes into an sdist beside the sources.
_SDIST_GENERATED = ("PKG-INFO", "setup.cfg", "src/ontheloop.egg-info/")


class BuildFailedError(RuntimeError):
    """The tree cannot be built: a package file is missing from it, or the backend refused it and its output's end is here."""


def _tracked(root: Path, prefix: str) -> dict[str, bytes]:
    gone = [p for p in release_table.deleted_paths(root) if p.startswith(prefix)]
    if gone:
        raise BuildFailedError(f"deleted here but not staged: {', '.join(gone)}; stage the deletion or restore the file")
    return {p[len(prefix) :]: (root / p).read_bytes() for p in release_table.tracked_paths(root) if p.startswith(prefix)}


def build(dest: Path, root: Path | None = None) -> tuple[Path, Path]:
    """Build the sdist, and the wheel from that sdist, into dest without network access; return (wheel, sdist).

    The backend is this environment's setuptools, whichever version that is: the pin in pyproject.toml is for installs.
    """
    root = root or _common.ROOT
    with tempfile.TemporaryDirectory() as scratch:
        tree = Path(scratch) / "tree"
        for name, data in _tracked(root, BUILD_ROOT).items():
            target = tree / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        options = ["--no-isolation", "--skip-dependency-check", "--outdir", str(dest)]
        command = [sys.executable, "-m", "build", *options, str(tree)]
        result = _common.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=scratch)
    if result.returncode != 0:
        raise BuildFailedError((result.stdout + result.stderr)[-2000:])
    (wheel,), (sdist,) = dest.glob("*.whl"), dest.glob("*.tar.gz")
    return wheel, sdist


def _wheel_package(wheel: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if not n.split("/")[0].endswith(".dist-info")]
        return {name: archive.read(name) for name in names}


def _sdist_sources(sdist: Path, tracked: dict[str, bytes]) -> dict[str, bytes]:
    held: dict[str, bytes] = {}
    with tarfile.open(sdist) as archive:
        for member in archive.getmembers():
            name = member.name.partition("/")[2]
            handle = archive.extractfile(member)
            if handle is not None and (name in tracked or not name.startswith(_SDIST_GENERATED)):
                held[name] = handle.read()
    return held


def _differences(label: str, held: dict[str, bytes], tracked: dict[str, bytes], required: set[str]) -> list[str]:
    extra = [f"{label} holds {name}, which is not tracked in the package" for name in held.keys() - tracked.keys()]
    absent = [f"{label} leaves out {name}" for name in required - held.keys()]
    changed = [
        f"{label} holds {name} with other content" for name in held.keys() & tracked.keys() if held[name] != tracked[name]
    ]
    return sorted(extra + absent + changed)


def _cannot_ship(path: str, table: release_table.Table) -> str | None:
    row = table.resolve(path)
    if row is None or row.kind != "bucket" or row.bucket == release_table.REASONED:
        return f"{release_table.describe(path, row)}: only a file whose whole row is a bucket that ships may be packaged"
    is_code = PurePosixPath(path).suffix == ".py" or PurePosixPath(path).name == TYPE_MARKER
    if not is_code and (path not in table.files or row.bucket != _DATA_BUCKET):
        return f"{path}: a data file needs its own {_DATA_BUCKET} row in {release_table.CONTRACT_REL}"
    return None


def content_problems(
    wheel: Path, sdist: Path, root: Path | None = None, table: release_table.Table | None = None
) -> list[str]:
    """Return every way the two archives differ from the tracked, shippable package; an empty list is a pass."""
    root = root or _common.ROOT
    table = table or release_table.load(root / release_table.CONTRACT_REL)
    package, project = _tracked(root, SOURCE), _tracked(root, BUILD_ROOT)
    in_sdist = {name for name in project if name.startswith("src/")} | {"pyproject.toml", "LICENSE"}
    held = _sdist_sources(sdist, project)
    # Only src/ is row-checked below, so no other tracked file of the build folder may enter the sdist.
    unclassified = sorted(held.keys() & project.keys() - in_sdist)
    rows = [_cannot_ship(SOURCE + name, table) for name in sorted(package)]
    return [
        *_differences("the wheel", _wheel_package(wheel), package, set(package)),
        *_differences("the sdist", held, project, in_sdist),
        *[f"the sdist holds {name}; only src/, pyproject.toml and LICENSE may" for name in unclassified],
        *[problem for problem in rows if problem],
    ]
