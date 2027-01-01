"""Install one named set of Python packages in a CI job with uv, at the versions the compiled files record.

When those files carry hashes, every file is checked against its recorded hash and a package without one is refused.

Usage: python3 -I scripts/ci/install_python.py [--venv DIR] SET. --venv creates DIR and installs there; without it the
packages go into the interpreter that runs this script. Standard library only: it runs before anything is installed. The
requirements files and the ontheloop package come from this script's own checkout.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Compiled files of exact versions. FLOORS names packages only; their versions come from these two.
RUNTIME = "requirements.txt"
DEV = "requirements-dev.txt"
FLOORS = "requirements-fast.txt"


@dataclass(frozen=True)
class Install:
    """One set: requirements files, and packages by name at the versions the compiled files record."""

    files: tuple[str, ...] = ()
    names: tuple[str, ...] = ()


# One home for what a CI job may install. Every set but `uv` also installs the ontheloop package from this checkout.
SETS: dict[str, Install] = {
    "uv": Install(),
    "light": Install(names=("pyyaml", "pydantic")),
    "clients": Install(names=("pyyaml", "pydantic", "boto3", "requests", "networkx")),
    "runtime": Install(files=(RUNTIME,)),
    "acceptance": Install(files=(RUNTIME, FLOORS)),
    "pull-request": Install(files=(FLOORS, DEV)),
    "full": Install(files=(RUNTIME, DEV)),
}
_ENTRY_RE = re.compile(r"^([A-Za-z0-9][\w.-]*)==([^\s;\\]+)(?:[ \t]*\\\n[ \t]*--hash=\S+)*", re.MULTILINE)
_NAME_RE = re.compile(r"^([A-Za-z0-9][\w.-]*)(\[[\w,-]+\])?", re.MULTILINE)


def _checkout() -> Path:
    """The checkout this file is in, which is not always the current folder: a job can call the script of another one."""
    git = ["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--show-toplevel"]
    return Path(subprocess.run(git, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip())


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pinned(requirement: str, root: Path) -> str:
    """`name[extra]` at the version the compiled files record; a package neither records is refused by name."""
    name, extras = _NAME_RE.findall(requirement)[0]
    for file in (RUNTIME, DEV):
        for entry in _ENTRY_RE.finditer((root / file).read_text(encoding="utf-8")):
            if _normal(entry[1]) == _normal(name):
                return f"{entry[1]}{extras}=={entry[2]}"
    raise SystemExit(f"install_python: neither {RUNTIME} nor {DEV} records {name}")


def commands(name: str, python: str, root: Path) -> list[list[str]]:
    """The uv commands that install one set into `python`: the checked packages, then the package from the checkout."""
    from scripts.checks.deps.package_install import EXTRAS, PACKAGE  # noqa: PLC0415 -- main() puts this checkout on the path

    chosen = SETS[name]
    if chosen == Install():
        return []
    install = [sys.executable, "-m", "uv", "pip", "install", "--python", python]
    locks = [part for file in (RUNTIME, DEV) for part in ("-c", str(root / file))]
    files = [part for file in chosen.files if file != FLOORS for part in ("-r", str(root / file))]
    names = list(chosen.names)
    hashes, build = _hash_flags(root)
    if FLOORS in chosen.files:
        names += [match[0] for match in _NAME_RE.finditer((root / FLOORS).read_text(encoding="utf-8"))]
    return [
        [*install, *hashes, "--only-binary", ":all:", *locks, *files, *(pinned(need, root) for need in names)],
        [*install, "--no-deps", *build, "-e", str(root / PACKAGE) + (EXTRAS if chosen.files else "")],
    ]


def hashed(root: Path) -> bool:
    """Whether both compiled files record file hashes, which decides how CI installs and what the guards ask for."""
    files = [root / file for file in (RUNTIME, DEV)]
    return all(file.is_file() and "--hash=" in file.read_text(encoding="utf-8") for file in files)


def _hash_flags(root: Path) -> tuple[list[str], list[str]]:
    """(install, package build) flags; empty until the compiled files carry hashes."""
    if not hashed(root):
        return [], []
    return ["--require-hashes"], ["--require-build-hashes", "--build-constraints", str(root / DEV)]


def _uv_entry(root: Path) -> str:
    for entry in _ENTRY_RE.finditer((root / DEV).read_text(encoding="utf-8")):
        if entry[1] == "uv":
            return entry[0]
    raise SystemExit(f"install_python: {DEV} does not record uv")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="install_python.py")
    parser.add_argument("--venv", type=Path)
    parser.add_argument("set", choices=SETS)
    asked = parser.parse_args(argv)
    root = _checkout()
    sys.path.append(str(root))
    pip = [sys.executable, "-m", "pip", "install", *_hash_flags(root)[0], "--no-deps", "--only-binary", ":all:"]
    subprocess.run([*pip, "-r", "/dev/stdin"], input=_uv_entry(root), text=True, encoding="utf-8", check=True)
    python = sys.executable
    if asked.venv:
        subprocess.run([python, "-m", "venv", str(asked.venv)], check=True)
        python = str((asked.venv / "bin" / "python").absolute())
    for command in commands(asked.set, python, root):
        subprocess.run(command, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
