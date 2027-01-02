"""scripts/ci/recorded_versions.py: every pip install in CI takes versions the repository records."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from scripts.checks.deps.package_install import PACKAGE
from scripts.ci import recorded_versions as guard
from scripts.ci.install_python import DEV, RUNTIME
from scripts.paths import current

LOCAL = "-e packages/ontheloop-py"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    files = {
        "requirements.txt": "# compiled\nboto3==1.2.3 \\\n    --hash=sha256:aa\npyyaml==6.0.5\n    # via -r requirements.in\n",
        "requirements-dev.txt": "ruff==0.17.8 --hash=sha256:cc\n",
        "requirements-fast.txt": "ruff==0.17.8\npyyaml>=6\npytest>=9\n",
        "docker/persona/requirements-persona.txt": "pydantic==2.0.0 --hash=sha256:bb\n",
        "packages/ontheloop-py/pyproject.toml": (
            '[project]\nname = "ontheloop"\ndependencies = []\n'
            '[project.optional-dependencies]\naws = ["boto3>=1"]\ngithub = []\n'
        ),
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    "arguments",
    [
        "pyyaml -c requirements.txt",
        "-q PyYAML --constraint requirements.txt",
        f"pyyaml boto3 -c requirements.txt {LOCAL}",
        LOCAL,
        "pyyaml -c requirements.txt  # the only need",
        "-r requirements.txt",
        '-r requirements.txt -e "packages/ontheloop-py[aws,github]"',
        "-r requirements-fast.txt -r requirements.txt -c requirements-dev.txt pytest-free",
        'pyyaml -c "$GITHUB_WORKSPACE/main/requirements.txt"',
        'pyyaml -c "${{ github.workspace }}/requirements.txt"',
        "pyyaml -c ./requirements.txt",
        "--no-index --find-links w --require-hashes --no-deps --only-binary :all: -r docker/persona/requirements-persona.txt",
    ],
)
def test_a_recorded_install_passes(root: Path, arguments: str) -> None:
    (root / "requirements-dev.txt").write_text("ruff==0.17.8\npytest==9.2.0\npytest-free==1\n", encoding="utf-8")
    assert guard.gaps(arguments, root) == []


@pytest.mark.parametrize(
    ("arguments", "named"),
    [
        ("pyyaml", "pyyaml"),
        (f"pyyaml {LOCAL}", "pyyaml"),
        ("requests -c requirements.txt", "requests"),
        ("pyyaml==6.0.5", "pyyaml==6.0.5"),
        ("pyyaml>=6 -c requirements.txt", "pyyaml>=6"),
        ("--upgrade pyyaml -c requirements.txt", "--upgrade"),
        ("--upgrade pip", "pip"),
        ("-U pyyaml -c requirements.txt", "-U"),
        ("--index-url https://x.example/simple pyyaml -c requirements.txt", "--index-url"),
        ("-r requirements-fast.txt", "pytest from requirements-fast.txt"),
        ("-r requirements-fast.txt -c requirements-dev.txt", "pyyaml from requirements-fast.txt"),
        ("-r absent.txt", "-r absent.txt"),
        ("-r ../outside.txt", "-r ../outside.txt"),
        ("pyyaml -c sub/requirements.txt", "-c sub/requirements.txt"),
        ("pyyaml -c absent.txt", "-c absent.txt"),
        ("pyyaml -c requirements-fast.txt", "-c requirements-fast.txt"),
        ('-e "packages/ontheloop-py[aws]"', "boto3 from packages/ontheloop-py[aws]"),
        ("-e other", "-e other"),
        ("$PACKAGES", "$PACKAGES"),
        ("git+https://x.example/a.git", "git+https://x.example/a.git"),
        ("./dist/a.whl", "./dist/a.whl"),
        ("-rrequirements.txt", "-rrequirements.txt"),
        ('pyyaml -c requirements.txt"', "pyyaml -c requirements.txt"),
        ("-q -c requirements.txt", "an install that names no package or file"),
        ("-r nested.txt", "-r other.txt in nested.txt"),
        ("-r index.txt", "--extra-index-url https://x.example/simple in index.txt"),
        ("-r wildcard.txt", "pyyaml from wildcard.txt"),
        ("pyyaml -c wildcard.txt", "-c wildcard.txt"),
        ("-r marker.txt", "pyyaml from marker.txt"),
        ('-e "packages/ontheloop-py[absent]"', "-e packages/ontheloop-py[absent] names an extra"),
    ],
)
def test_an_unrecorded_install_is_named(root: Path, arguments: str, named: str) -> None:
    (root.parent / "outside.txt").write_text("requests==1\n", encoding="utf-8")
    (root / "nested.txt").write_text("-r other.txt\npyyaml==6.0.5\n", encoding="utf-8")
    (root / "index.txt").write_text("--extra-index-url https://x.example/simple\npyyaml==6.0.5\n", encoding="utf-8")
    (root / "wildcard.txt").write_text("pyyaml==6.*\n", encoding="utf-8")
    (root / "marker.txt").write_text("pyyaml==6.0.5 ; python_version < '3'\n", encoding="utf-8")
    assert any(gap.startswith(named) for gap in guard.gaps(arguments, root))


@pytest.mark.parametrize(
    "line",
    [
        "./dist/a.whl",
        "../a",
        "/abs/x.whl",
        "'./a b.whl'",
        "$WHEELS",
        "${WHEELS}/a.whl",
        "https://x.example/a.whl",
        "git+https://x.example/a.git",
        "pyyaml/dist/a.whl",
        "pyyaml @ https://x.example/a.whl",
        "pyyaml==${VERSION}",
        "pyyaml>=6 ./dist/a.whl",
        "pyyaml[${EXTRA}]",
        "pyyaml[./a]==6.0.5",
    ],
)
@pytest.mark.parametrize("above", ["pyyaml==6.0.5", "# a comment that ends in a backslash \\"])
def test_a_path_line_in_a_requirements_file_is_named(root: Path, line: str, above: str) -> None:
    """rec-7869: a line that is not a package is named, also when the file or the constraints record the same name."""
    (root / "paths.txt").write_text(f"{above}\n{line}\nboto3==1.2.3\n", encoding="utf-8")
    assert guard.gaps("-r paths.txt -c requirements.txt", root) == [f"{line} in paths.txt is not a form this check reads"]


@pytest.mark.parametrize(
    "line",
    [
        "pyyaml",
        "PyYAML >= 6, <7,!=6.0.1",
        "pyyaml[x,y]~=6.0",
        "pyyaml>=1!6.0 ; python_version > '3'",
        "pyyaml>6 --hash=sha256:aa",
    ],
)
def test_a_package_line_takes_its_version_from_the_constraints(root: Path, line: str) -> None:
    (root / "open.txt").write_text(f"{line}\n", encoding="utf-8")
    assert guard.gaps("-r open.txt -c requirements.txt", root) == []
    assert guard.gaps("-r open.txt", root) == ["pyyaml from open.txt"]


def test_a_pin_below_a_comment_that_ends_in_a_backslash_is_read(root: Path) -> None:
    """pip never joins a comment line with the next line."""
    (root / "noted.txt").write_text("# a note \\\npyyaml==6.0.5\n", encoding="utf-8")
    assert guard.gaps("pyyaml -r noted.txt", root) == []


@pytest.mark.parametrize("extras", ["cloud-tools", "Cloud_Tools", "CLOUD.tools", " cloud-tools , github "])
def test_an_extra_is_matched_however_it_is_spelled(root: Path, extras: str) -> None:
    """rec-7871: pip compares extras by their normal form (PEP 685), and the extra's own packages still follow the rule."""
    project = root / "packages/ontheloop-py/pyproject.toml"
    project.write_text(project.read_text(encoding="utf-8").replace("aws =", "Cloud_tools ="), encoding="utf-8")
    install = f'-e "packages/ontheloop-py[{extras}]"'
    assert guard.gaps(f"{install} -c requirements.txt", root) == []
    assert guard.gaps(install, root) == [f"boto3 from packages/ontheloop-py[{extras}]"]


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".github/workflows/w.yml", "on: push\njobs:\n  j:\n    steps:\n      - run: python -m pip install requests\n"),
        (
            ".github/workflows/w.yml",
            "on: push\njobs:\n  j:\n    steps:\n      - run: a && .venv/bin/pip install -q requests && b\n",
        ),
        (".github/workflows/w.yml", 'on: push\njobs:\n  j:\n    steps:\n      - run: "pip install \\\\\\n  requests"\n'),
        (".github/workflows/w.yml", 'on: push\njobs:\n  j:\n    steps:\n      - run: uv pip install "requests"\n'),
        (
            ".github/actions/a/action.yml",
            "runs:\n  using: composite\n  steps:\n    - shell: bash\n      run: pip3 install requests\n",
        ),
        ("scripts/ci/x.sh", "#!/usr/bin/env bash\npip install requests\n"),
        ("scripts/ci/x.sh", "pip -q install requests\n"),
        ("scripts/ci/x.sh", "python -m pip --no-cache-dir install requests\n"),
        ("scripts/ci/x.sh", "python -mpip install requests\n"),
        ("scripts/ci/x.sh", "pip3.12 install requests\n"),
        ("scripts/ci/x.sh", "pip install < answers.txt requests\n"),
        ("scripts/ci/x.sh", 'pip install >"$LOG" requests\n'),
        (
            ".github/actions/a/b/action.yml",
            "runs:\n  using: composite\n  steps:\n    - shell: bash\n      run: pip install requests\n",
        ),
    ],
)
def test_every_surface_is_read(root: Path, path: str, text: str) -> None:
    (root / ".github/workflows").mkdir(parents=True)
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text, encoding="utf-8")

    (line,), installs = guard.unrecorded_installs(root)

    assert installs == 1
    assert line.startswith(path) and line.endswith(": requests")


@pytest.mark.parametrize(
    "line",
    [
        "pip install pyyaml -c requirements.txt 2>&1",
        "pip install pyyaml -c requirements.txt >> log &>all",
        "pip --disable-pip-version-check --python p install pyyaml -c requirements.txt",
        "pip install pyyaml --constraint=requirements.txt",
        "pip install --requirement=requirements.txt",
    ],
)
def test_a_redirect_or_flag_spelling_adds_no_gap(root: Path, line: str) -> None:
    (root / "scripts/ci").mkdir(parents=True)
    (root / "scripts/ci/x.sh").write_text(f"{line}\n", encoding="utf-8")

    assert guard.unrecorded_installs(root) == ([], 1)


def test_a_pin_followed_by_a_tab_and_a_comment_passes(root: Path) -> None:
    (root / "tabbed.txt").write_text("pyyaml==6.0.5\t# why\n", encoding="utf-8")

    assert guard.gaps("-r tabbed.txt", root) == []


def test_a_step_that_installs_nothing_is_not_counted(root: Path) -> None:
    workflows = root / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "w.yml").write_text(
        "on: push\njobs:\n  j:\n    steps:\n      - uses: ./x\n      - run: npm install -g y\n"
        "      - run: '# pip install z'\n  k: {uses: ./z.yml}\n",
        encoding="utf-8",
    )
    assert guard.unrecorded_installs(root) == ([], 0)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".github/workflows/w.yml", "jobs: [unclosed\n"),
        (".github/workflows/w.yml", "on: push\njobs:\n  j: pip install requests\n"),
        (".github/workflows/w.yml", "on: push\njobs:\n  j:\n    steps:\n      - pip install requests\n"),
        (".github/workflows/w.yml", "on: push\njobs:\n  j:\n    steps:\n      - run: [pip install requests]\n"),
        (".github/actions/a/action.yml", "runs:\n  using: composite\n  steps: pip install requests\n"),
        (".github/workflows/w.yml", "name: caf\udce9\n"),
    ],
)
def test_a_file_that_cannot_be_read_is_named(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True)
    (root / path).write_text(text, encoding="utf-8", errors="surrogateescape")

    (line,), installs = guard.unrecorded_installs(root)

    assert installs == 0
    assert line.startswith(f"{path}: ") and line.endswith("is not a file this check can read")


@pytest.mark.parametrize("path", [".github/workflows/w.yml", ".github/actions/a/action.yml", "scripts/ci/x.sh"])
def test_a_file_that_cannot_be_opened_is_named(root: Path, path: str) -> None:
    """rec-7871: a folder stands in for a file the runner may not open; both raise OSError."""
    (root / path).mkdir(parents=True)

    assert guard.unrecorded_installs(root) == ([f"{path}: is not a file this check can read"], 0)


@pytest.mark.parametrize("flag", ["-r", "-c"])
def test_a_requirements_file_that_cannot_be_read_is_named(root: Path, flag: str) -> None:
    (root / "latin.txt").write_bytes(b"pyyaml==6.0.5  # caf\xe9\n")

    assert f"{flag} latin.txt cannot be read" in guard.gaps(f"{flag} latin.txt", root)


def test_every_live_install_takes_a_recorded_version() -> None:
    found, installs = guard.unrecorded_installs(current().project_root)
    assert found == []
    assert installs > 50


@pytest.mark.timeout(10)
def test_a_line_of_repeated_options_is_read_quickly(root: Path) -> None:
    (root / "scripts/ci").mkdir(parents=True)
    (root / "scripts/ci/x.sh").write_text("pip " + "--python -! " * 40 + "\n", encoding="utf-8")

    assert guard.unrecorded_installs(root) == ([], 0)


@pytest.mark.timeout(10)
def test_a_line_of_repeated_versions_is_read_quickly(root: Path) -> None:
    line = "pyyaml" + "==1!1" * 200 + "!"
    (root / "long.txt").write_text(f"{line}\n", encoding="utf-8")

    assert guard.gaps("-r long.txt", root) == [f"{line} in long.txt is not a form this check reads"]


def test_the_reader_needs_no_packaging_library() -> None:
    """The fast tier's check runs it, so it may import the standard library, yaml and this repository only."""
    code = "import sys; sys.modules['packaging'] = None; from scripts.ci import recorded_versions"
    done = subprocess.run([sys.executable, "-c", code], cwd=current().project_root, capture_output=True, text=True)

    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    ("call", "named"),
    [
        ("python3 -I scripts/ci/install_python.py light", None),
        ("python3 -I scripts/ci/install_python.py --venv .venv runtime && python3 -m scripts.x", None),
        ('python3 -I "$GITHUB_WORKSPACE/tooling/scripts/ci/install_python.py" light && x', None),
        ('python3 -I scripts/ci/install_python.py "light"', None),
        ("x=$(python3 -I scripts/ci/install_python.py light)", None),
        ("(python3 -I scripts/ci/install_python.py light)", None),
        ('bash -c "python3 -I scripts/ci/install_python.py light"', None),
        ("python3 -I scripts/ci/install_python.py --venv ${{ runner.temp }}/v light", None),
        ("python3 -I scripts/ci/install_python.py --venv $(mktemp -d)/v \\\n light > log 2>&1", None),
        ("python3 -I scripts/ci/install_python.py light extra", "extra comes after the set"),
        ("python3 -I scripts/ci/install_python.py", "a call that names no set"),
        ("python3 -I scripts/ci/install_python.py lihgt", "lihgt is not a set"),
        ('python3 -I scripts/ci/install_python.py "$SET"', '"$SET" is not a set'),
        ("python3 -I scripts/ci/install_python.py --root x light", "--root is not a set"),
        ("python3 -I scripts/ci/install_python.py --venv=.venv light", "--venv=.venv is not a set"),
        ("python3 -I scripts/ci/install_python.py light --venv .venv", "--venv comes after the set"),
    ],
)
def test_a_call_of_the_installer_names_a_set_it_knows(root: Path, call: str, named: str | None) -> None:
    (root / "scripts/ci").mkdir(parents=True)
    (root / "scripts/ci/x.sh").write_text(f"#!/bin/bash\n{call}\n", encoding="utf-8")

    found, installs = guard.unrecorded_installs(root)

    assert installs == 1
    assert found == [] if named is None else [named in gap for gap in found] == [True]
    assert not any("None is not a set" in gap for gap in found)


@pytest.mark.parametrize(
    ("line", "named"),
    [
        ("pip install -r requirements.txt", True),
        (f"pip install pyyaml -c requirements.txt {LOCAL}", True),
        ("uv pip install -r requirements.txt", True),
        ("pip install --no-deps -r requirements.txt  # --require-hashes", True),
        ("pip install --require-hashes -r requirements.txt", False),
        ("pip install requests", False),
        ("python3 -I scripts/ci/install_python.py light", False),
    ],
)
def test_an_install_without_a_hash_check_is_named_once_the_versions_carry_hashes(root: Path, line: str, named: bool) -> None:
    """An install at an unrecorded version is named by the version rule alone, once."""
    (root / "scripts/ci").mkdir(parents=True)
    (root / "scripts/ci/x.sh").write_text(f"{line}\n", encoding="utf-8")

    assert [gap.startswith("scripts/ci/x.sh: ") for gap in guard.unchecked_installs(root)] == [True] * named
    (root / "requirements.txt").write_text("boto3==1.2.3\npyyaml==6.0.5\n", encoding="utf-8")
    assert guard.unchecked_installs(root) == []


def test_every_live_install_checks_a_recorded_hash() -> None:
    root = current().project_root
    assert guard.unchecked_installs(root) == []
    assert guard.unrecorded_installs(root)[1] > 50
    recorded = set()
    for name in (RUNTIME, DEV):
        entries = (root / name).read_text(encoding="utf-8").replace("\\\n", " ").splitlines()
        packages = [entry for entry in entries if entry[:1].isalnum()]
        assert len(packages) > 50 and [entry for entry in packages if "--hash=sha256:" not in entry] == []
        recorded |= {entry.split()[0] for entry in packages}
    build = tomllib.loads((root / PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]["requires"]
    assert {"uv", "pip"} <= {entry.split("==")[0] for entry in recorded} and set(build) <= recorded
