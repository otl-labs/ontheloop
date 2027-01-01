"""scripts/ci/install_python.py: the one way a CI job installs Python packages."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.checks.deps import package_install
from scripts.ci import install_python as installer
from scripts.paths import current, release_root

HASHES = " \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n    # via x\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    versions = {"boto3": "1.2", "networkx": "3.4", "pydantic": "2.0", "pyyaml": "6.0", "requests": "2.32"}
    runtime = "".join(f"{name}=={version}{HASHES}" for name, version in versions.items())
    (tmp_path / installer.RUNTIME).write_text(f"# compiled\n{runtime}", encoding="utf-8")
    dev = "".join(f"{name}=={version}{HASHES}" for name, version in {"pyjwt": "2.9", "pytest": "9.1", "uv": "0.14.0"}.items())
    (tmp_path / installer.DEV).write_text(f"# compiled\n{dev}", encoding="utf-8")
    (tmp_path / installer.FLOORS).write_text("# floors\npytest>=9\nPyJWT[crypto]>=2,<3\n\n# heavy: x\n", encoding="utf-8")
    return tmp_path


def _named(root: Path, name: str) -> tuple[list[str], list[str]]:
    """(requirements files, packages by name) the checked install of one set takes."""
    checked, _ = installer.commands(name, "py", root)
    files = [checked[at + 1] for at, word in enumerate(checked) if word == "-r"]
    return [Path(file).name for file in files], [word for word in checked if "==" in word]


def test_every_set_checks_hashes_and_then_builds_the_package_with_a_checked_backend(root: Path) -> None:
    for name in installer.SETS:
        if name == "uv":
            assert installer.commands(name, "py", root) == []
            continue
        checked, package = installer.commands(name, "py", root)
        uv = [sys.executable, "-m", "uv", "pip", "install", "--python", "py"]
        locks = ["-c", str(root / installer.RUNTIME), "-c", str(root / installer.DEV)]
        assert checked[:14] == [*uv, "--require-hashes", "--only-binary", ":all:", *locks]
        flags = ["--no-deps", "--require-build-hashes", "--build-constraints", str(root / installer.DEV)]
        extras = package_install.EXTRAS if installer.SETS[name].files else ""
        assert package == [*uv, *flags, "-e", f"{root / package_install.PACKAGE}{extras}"]


def test_a_set_takes_its_files_and_the_recorded_version_of_each_name(root: Path) -> None:
    floors = ["pytest==9.1", "pyjwt[crypto]==2.9"]
    assert _named(root, "light") == ([], ["pyyaml==6.0", "pydantic==2.0"])
    clients = ["pyyaml==6.0", "pydantic==2.0", "boto3==1.2", "requests==2.32", "networkx==3.4"]
    assert _named(root, "clients") == ([], clients)
    assert _named(root, "runtime") == ([installer.RUNTIME], [])
    assert _named(root, "acceptance") == ([installer.RUNTIME], floors)
    assert _named(root, "pull-request") == ([installer.DEV], floors)
    assert _named(root, "full") == ([installer.RUNTIME, installer.DEV], [])


def test_a_package_no_compiled_file_records_is_refused_by_name(root: Path) -> None:
    runtime = (root / installer.RUNTIME).read_text(encoding="utf-8")
    (root / installer.RUNTIME).write_text(runtime.replace(f"requests==2.32{HASHES}", ""), encoding="utf-8")
    with pytest.raises(SystemExit, match="records requests"):
        installer.commands("clients", "py", root)


def test_a_missing_uv_record_is_refused_by_name(root: Path) -> None:
    (root / installer.DEV).write_text(f"uvloop==0.21{HASHES}", encoding="utf-8")
    with pytest.raises(SystemExit, match=f"{installer.DEV} does not record uv"):
        installer._uv_entry(root)


@pytest.mark.parametrize("venv", [True, False])
def test_uv_itself_is_installed_first_and_by_hash(root: Path, monkeypatch: pytest.MonkeyPatch, venv: bool) -> None:
    ran: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(installer, "_checkout", lambda: root)
    monkeypatch.setattr(installer.subprocess, "run", lambda command, **options: ran.append((command, options)))

    assert installer.main([*(["--venv", "env"] if venv else []), "light"]) == 0

    (bootstrap, options), *rest = ran
    assert bootstrap[1:4] == ["-m", "pip", "install"] and "--require-hashes" in bootstrap
    assert options["input"] == "uv==0.14.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb"
    assert all(kept["check"] is True for _, kept in ran)
    target = str(Path("env/bin/python").absolute()) if venv else sys.executable
    assert [command for command, _ in rest[1 if venv else 0 :]] == installer.commands("light", target, root)
    assert not venv or rest[0][0] == [sys.executable, "-m", "venv", "env"]


def test_a_failed_install_stops_the_job(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(command: list[str], **_: object) -> None:
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(installer, "_checkout", lambda: root)
    monkeypatch.setattr(installer.subprocess, "run", refuse)
    with pytest.raises(subprocess.CalledProcessError):
        installer.main(["light"])


def test_the_live_sets_name_only_recorded_packages() -> None:
    for name in installer.SETS:
        installer.commands(name, "py", current().project_root)


def test_it_runs_before_anything_is_installed() -> None:
    """Without site-packages, as on a fresh runner: it and the one module it loads need nothing but Python."""
    root = current().project_root
    code = (
        "import runpy, subprocess, sys; ran = [];"
        "subprocess.run = lambda c, **k: ran.append(c) or type('R', (), {'stdout': sys.argv[2]});"
        "main = runpy.run_path(sys.argv[1])['main']; assert main(['full']) == 0; print(ran[-1][-1])"
    )
    script = root / "scripts/ci/install_python.py"
    ran = subprocess.run(
        [sys.executable, "-I", "-S", "-c", code, str(script), str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd="/",
    )
    assert ran.stdout.strip() == f"{root / package_install.PACKAGE}{package_install.EXTRAS}", ran.stderr


def test_the_files_are_those_of_the_scripts_own_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert installer._checkout() == release_root()


def test_compiled_files_without_hashes_hold_the_versions_only(root: Path) -> None:
    """The state before rec-7597 adds the hashes, and of any older commit a deploy checks out."""
    for file in (installer.RUNTIME, installer.DEV):
        text = (root / file).read_text(encoding="utf-8")
        (root / file).write_text(text.replace(HASHES, "\n    # via x\n"), encoding="utf-8")

    for command in installer.commands("light", "py", root):
        assert not [word for word in command if "hashes" in word or word == "--build-constraints"]
    assert _named(root, "light") == ([], ["pyyaml==6.0", "pydantic==2.0"])
    assert installer._uv_entry(root) == "uv==0.14.0"
