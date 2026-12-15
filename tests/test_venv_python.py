"""Wrapper-fallback tests for bin/venv-python (Trap B, Decision 148).

Invokes the real script via subprocess in a temp repo layout (tmp_path/bin/venv-python), so
REPO_ROOT resolves relative to the copy -- no real .venv or PATH state is touched. This is the
wrapper's own test home (a new home; unrelated to tests/test_verification_graduation.py's vg
materializer coverage).
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).parent.parent
_WRAPPER_SRC = _REPO_ROOT / "bin" / "venv-python"
_VERSION_FILE = _REPO_ROOT / ".python-version"
_VERSION_RE = re.compile(r"([0-9]+)\.([0-9]+)(?:\.[0-9]+)?")
_EXEC_BITS = stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH


def _install_wrapper(repo: Path) -> Path:
    bin_dir = repo / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    dest = bin_dir / "venv-python"
    shutil.copy(_WRAPPER_SRC, dest)
    dest.chmod(dest.stat().st_mode | _EXEC_BITS)
    shutil.copy(_VERSION_FILE, repo / ".python-version")
    return dest


def _make_fake_interpreter(path: Path, importable: bool) -> None:
    """A minimal shell shim standing in for a system python on PATH.

    When ``importable`` is True it delegates to the real interpreter running this test (so
    `exec "$PYTHON" "$@"` still runs real Python end-to-end); when False it always exits
    non-zero, simulating an interpreter that cannot import the sentinel dep.
    """
    if importable:
        script = f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n'
    else:
        script = "#!/usr/bin/env bash\nexit 1\n"
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | _EXEC_BITS)


@pytest.fixture(autouse=True)
def _clear_parity_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Inside the CI-parity child these are set; the fallback and fail-loud tests must not inherit them."""
    monkeypatch.delenv("OTL_VENV_PYTHON", raising=False)
    monkeypatch.delenv("OTL_FAST_TIER_ENV", raising=False)


class TestVenvPythonWrapper:
    def test_resolves_venv_when_present(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        venv_bin = tmp_path / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        os.symlink(sys.executable, venv_bin / "python")

        result = subprocess.run(
            [str(wrapper), "-c", "print('venv-resolved')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0
        assert "venv-resolved" in result.stdout

    def test_a_missing_script_exits_1_never_the_hook_block_code(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        venv_bin = tmp_path / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        os.symlink(sys.executable, venv_bin / "python")
        (tmp_path / "present.py").write_text("import sys; print('ran', sys.argv[1])\n", encoding="utf-8")

        def run(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run([str(wrapper), *args], capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)

        missing = run(".claude/hooks/gone.py")
        assert missing.returncode == 1
        assert "script not found: .claude/hooks/gone.py" in missing.stderr
        present = run("present.py", "x")
        assert (present.returncode, present.stdout.strip()) == (0, "ran x")
        assert run("-c", "raise SystemExit(2)").returncode == 2
        assert run("-Im", "json.tool", "--help").returncode == 0
        assert run("-Ic", "print(1)").stdout.strip() == "1"

    def test_falls_back_to_dep_bearing_system_interpreter_when_venv_absent(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        fake_path_dir = tmp_path / "fakebin"
        fake_path_dir.mkdir()
        _make_fake_interpreter(fake_path_dir / "python3", importable=True)

        env = dict(os.environ)
        env["PATH"] = f"{fake_path_dir}:{env['PATH']}"

        result = subprocess.run(
            [str(wrapper), "-c", "import pydantic; print('fallback-resolved')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        assert result.returncode == 0
        assert "fallback-resolved" in result.stdout

    def test_fail_loud_when_no_interpreter_can_import_sentinel(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        fake_path_dir = tmp_path / "fakebin"
        fake_path_dir.mkdir()
        _make_fake_interpreter(fake_path_dir / "python3", importable=False)
        _make_fake_interpreter(fake_path_dir / "python", importable=False)

        env = dict(os.environ)
        env["PATH"] = f"{fake_path_dir}:{env['PATH']}"

        result = subprocess.run(
            [str(wrapper), "-c", "print('should not run')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        assert result.returncode == 1
        assert "ERROR" in result.stderr
        assert "pydantic" in result.stderr
        assert "should not run" not in result.stdout


def _make_off_version_interpreter(path: Path, reported_minor: str) -> None:
    """A shim that imports the sentinel fine but reports a non-target minor version.

    Simulates the observed defect: a fresh cloud dev container whose default python carries
    pydantic but runs a minor ahead of the one CI pins. The wrapper's qualify-probe raises
    SystemExit and its diagnostic probe prints the version, so the two are distinguished by
    argument text -- SystemExit is matched FIRST because the qualify-probe contains both markers.
    """
    script = f"""#!/usr/bin/env bash
for arg in "$@"; do
    case "$arg" in
        *SystemExit*) exit 3 ;;
        *version_info*) echo "{reported_minor}"; exit 0 ;;
    esac
done
exec "{sys.executable}" "$@"
"""
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | _EXEC_BITS)


def _required_minor() -> str:
    declared = _VERSION_FILE.read_text(encoding="utf-8").strip()
    match = _VERSION_RE.fullmatch(declared)
    assert match, f".python-version {declared!r} is not MAJOR.MINOR[.PATCH]"
    return f"{match.group(1)}.{match.group(2)}"


class TestFallbackVersionGate:
    """The fallback admits an interpreter only when the sentinel imports AND the minor matches."""

    def test_rejects_sentinel_bearing_interpreter_on_wrong_minor(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        fake_path_dir = tmp_path / "fakebin"
        fake_path_dir.mkdir()
        _make_off_version_interpreter(fake_path_dir / "python3", reported_minor="3.14")
        _make_off_version_interpreter(fake_path_dir / "python", reported_minor="3.14")

        env = dict(os.environ)
        env["PATH"] = f"{fake_path_dir}:{env['PATH']}"

        result = subprocess.run(
            [str(wrapper), "-c", "print('should not run')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        assert result.returncode == 1
        assert "should not run" not in result.stdout
        assert _required_minor() in result.stderr
        assert "3.14" in result.stderr

    def test_wrong_minor_diagnostic_is_distinct_from_missing_sentinel(self, tmp_path: Path) -> None:
        """An off-version interpreter must not be reported as a missing dependency.

        The pre-existing sentinel message names pydantic and tells the operator to pip install;
        that remediation is wrong for a version mismatch and would send them in a circle.
        """
        wrapper = _install_wrapper(tmp_path)
        fake_path_dir = tmp_path / "fakebin"
        fake_path_dir.mkdir()
        _make_off_version_interpreter(fake_path_dir / "python3", reported_minor="3.14")
        _make_off_version_interpreter(fake_path_dir / "python", reported_minor="3.14")

        env = dict(os.environ)
        env["PATH"] = f"{fake_path_dir}:{env['PATH']}"

        result = subprocess.run([str(wrapper), "-c", "print('x')"], capture_output=True, text=True, encoding="utf-8", env=env)
        assert "cannot import" not in result.stderr

    def test_venv_interpreter_is_not_version_probed(self, tmp_path: Path) -> None:
        """Deliberate scope limit: only the FALLBACK is gated.

        A .venv is an operator artifact rather than an automatic choice, and this wrapper runs on
        the PreToolUse hook path fired for every harness edit -- probing it would add an
        interpreter start-up to each one. Pinned so a later change to probe it is a deliberate
        edit to this test rather than a silent latency regression.
        """
        wrapper = _install_wrapper(tmp_path)
        venv_bin = tmp_path / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        _make_off_version_interpreter(venv_bin / "python", reported_minor="3.14")

        result = subprocess.run(
            [str(wrapper), "-c", "print('venv-used-unprobed')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0
        assert "venv-used-unprobed" in result.stdout


class TestRequiredMinorPinnedToSources:
    """.python-version is the one source; every copy that cannot read it is held equal to it here."""

    def test_matches_pyproject_mypy_python_version(self) -> None:
        pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        assert pyproject["tool"]["mypy"]["python_version"] == _required_minor()

    def test_matches_pyproject_ruff_target_version(self) -> None:
        pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        assert pyproject["tool"]["ruff"]["target-version"] == "py" + _required_minor().replace(".", "")

    def test_matches_dot_python_version(self) -> None:
        """.python-version is what dependabot resolves the pip-compile closure under and what the wrapper's
        fallback reads, so it must parse, and the wrapper must not restate a minor beside it."""
        declared = _VERSION_FILE.read_text(encoding="utf-8").strip()
        assert _VERSION_RE.fullmatch(declared), f".python-version {declared!r} is not MAJOR.MINOR[.PATCH]"
        assert not re.search(r'REQUIRED_PYTHON_MINOR="[0-9]', _WRAPPER_SRC.read_text(encoding="utf-8"))

    def test_matches_every_setup_python_pin_in_workflows(self) -> None:
        workflows = sorted((_REPO_ROOT / ".github" / "workflows").glob("*.yml"))
        assert workflows, "no workflow files found"
        problems: list[str] = []
        setup_steps = 0
        for workflow in workflows:
            doc = yaml.safe_load(workflow.read_text(encoding="utf-8")) or {}
            for job_id, job in (doc.get("jobs") or {}).items():
                checkout_paths: set[str] = set()
                for step in job.get("steps") or []:
                    uses = str(step.get("uses", ""))
                    with_ = step.get("with") or {}
                    if uses.startswith("actions/checkout@"):
                        path = str(with_.get("path", "."))
                        checkout_paths.add("." if path in ("", ".") else path)
                        continue
                    if not uses.startswith("actions/setup-python@"):
                        continue
                    setup_steps += 1
                    where = f"{workflow.name}:{job_id}:{step.get('name')!r}"
                    if "python-version" in with_:
                        problems.append(f"{where} writes python-version")
                    admitted = {".python-version" if p == "." else f"{p}/.python-version" for p in checkout_paths}
                    if with_.get("python-version-file") not in admitted:
                        problems.append(f"{where} python-version-file {with_.get('python-version-file')!r} not in {admitted}")
                    if re.search(r"[0-9]+\.[0-9]+", str(step.get("name", ""))):
                        problems.append(f"{where} names a version")
        assert setup_steps, "no setup-python steps found in any workflow"
        assert not problems, problems


def _make_on_target_interpreter(path: Path) -> None:
    """A shim whose qualify-probe always passes, standing in for an interpreter on the declared minor."""
    script = (
        '#!/usr/bin/env bash\nfor a in "$@"; do case "$a" in *SystemExit*) exit 0 ;; esac; done\n'
        f'exec "{sys.executable}" "$@"\n'
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | _EXEC_BITS)


class TestFallbackReadsPythonVersionFile:
    """The fallback takes its minor from .python-version and fails loud without it; a present .venv reads nothing."""

    def _run(self, wrapper: Path, fake_dir: Path) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["PATH"] = f"{fake_dir}:{env['PATH']}"
        return subprocess.run([str(wrapper), "-c", "print('ran')"], capture_output=True, text=True, encoding="utf-8", env=env)

    def test_missing_file_fails_loud(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        (tmp_path / ".python-version").unlink()
        fake_dir = tmp_path / "fakebin"
        fake_dir.mkdir()
        for name in ("python3", "python"):
            (fake_dir / name).write_text("#!/usr/bin/env bash\necho interpreter-ran\nexit 0\n", encoding="utf-8")
            (fake_dir / name).chmod(0o755)
        result = self._run(wrapper, fake_dir)
        assert result.returncode == 1
        assert ".python-version" in result.stderr
        assert "interpreter-ran" not in result.stdout

    @pytest.mark.parametrize("declared", ["3.99", "3.99.1"])
    def test_file_names_the_admitted_minor(self, tmp_path: Path, declared: str) -> None:
        wrapper = _install_wrapper(tmp_path)
        (tmp_path / ".python-version").write_text(f"{declared}\n", encoding="utf-8")
        admitted = tmp_path / "admitted"
        admitted.mkdir()
        for name in ("python3", "python"):
            _make_on_target_interpreter(admitted / name)
        result = self._run(wrapper, admitted)
        assert result.returncode == 0, result.stderr
        assert "ran" in result.stdout

        rejected = tmp_path / "rejected"
        rejected.mkdir()
        _make_off_version_interpreter(rejected / "python3", reported_minor="3.12")
        _make_off_version_interpreter(rejected / "python", reported_minor="3.12")
        result = self._run(wrapper, rejected)
        assert result.returncode == 1
        assert "3.99" in result.stderr

    def test_present_venv_ignores_the_file(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        (tmp_path / ".python-version").unlink()
        venv_bin = tmp_path / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        _make_fake_interpreter(venv_bin / "python", importable=True)
        result = subprocess.run([str(wrapper), "-c", "print('venv-ran')"], capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 0, result.stderr
        assert "venv-ran" in result.stdout


class TestVenvPythonOverride:
    def _run(self, wrapper: Path, override: str | None, *args: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ}
        if override is not None:
            env["OTL_VENV_PYTHON"] = override
        return subprocess.run([str(wrapper), *args], capture_output=True, text=True, encoding="utf-8", env=env)

    def _present_venv(self, repo: Path) -> None:
        venv_bin = repo / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        shim = venv_bin / "python"
        shim.write_text("#!/usr/bin/env bash\necho venv-python-ran\n", encoding="utf-8")
        shim.chmod(shim.stat().st_mode | _EXEC_BITS)

    def test_override_wins_over_present_venv(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        self._present_venv(tmp_path)

        result = self._run(wrapper, sys.executable, "-c", "print('override-ran')")

        assert result.returncode == 0
        assert result.stdout.strip() == "override-ran"

    def test_non_executable_override_exits_1_without_running_venv(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        self._present_venv(tmp_path)
        missing = str(tmp_path / "nope" / "python")

        result = self._run(wrapper, missing, "-c", "print(1)")

        assert result.returncode == 1
        assert f"ERROR: OTL_VENV_PYTHON is set but not executable: {missing}" in result.stderr
        assert "venv-python-ran" not in result.stdout

    def test_unset_override_keeps_venv_resolution(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)
        self._present_venv(tmp_path)

        result = self._run(wrapper, None, "-c", "print(1)")

        assert result.stdout.strip() == "venv-python-ran"

    def test_missing_script_still_exits_1_under_override(self, tmp_path: Path) -> None:
        wrapper = _install_wrapper(tmp_path)

        result = self._run(wrapper, sys.executable, str(tmp_path / "absent.py"))

        assert result.returncode == 1
        assert "script not found" in result.stderr
