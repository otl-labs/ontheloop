"""Mirror test for scripts/checks/ci_guards/validate_workflow_dependency_install.py (ULF-01
forward-fix). Every red case calls the real check entrypoint
(check_workflow_dependency_installs / validate_workflow_dependency_install), never a reimplemented
negated assertion (rec-3952's class).

Fixture invocations target REAL, importable modules so the NEED predicate exercises the genuine
scripts.dependency_graph closure walk rather than a synthetic stand-in:
  - scripts.checks.misc.validate_ghas_probe: needs yaml transitively (scripts.checks.registry ->
    scripts.checks._common's module-level `import yaml`) -- the "needs install" fixture target.
  - scripts.ci.convergence_classify: stdlib-only top to bottom (verified) -- the "no install
    needed" fixture target, mirroring terraform-apply-sandbox.yml's two legitimately-bare jobs.
"""

from __future__ import annotations

import contextlib
import io
import re
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.ci_guards import _manifest, _package_install
from scripts.checks.ci_guards.validate_workflow_dependency_install import (
    _blank_shell_comments,
    _module_needs_third_party,
    _module_to_path,
    _top_level_third_party_roots,
    check_workflow_dependency_installs,
    validate_workflow_dependency_install,
)
from scripts.paths import use_project
from tests.fixtures.declared_testpaths import declare_source_roots
from tests.fixtures.project_root import fixture_project, make_fixture_project  # noqa: F401

_MODULE = "scripts.checks.ci_guards.validate_workflow_dependency_install"
_NEEDS_INSTALL = "scripts.checks.misc.validate_ghas_probe"
_NO_INSTALL_NEEDED = "scripts.ci.convergence_classify"


def _write_workflow(tmp_path: Path, name: str, text: str) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / name).write_text(text, encoding="utf-8")


def _write_recorded_versions(root: Path) -> None:
    """The files an install reads its versions from: one pinned requirements file and the local package's metadata."""
    (root / "requirements.txt").write_text("pyyaml==6.0.5\n", encoding="utf-8")
    package = root / "packages" / "ontheloop-py"
    package.mkdir(parents=True, exist_ok=True)
    (package / "pyproject.toml").write_text('[project]\nname = "ontheloop"\ndependencies = []\n', encoding="utf-8")


def _workflow(job_steps: str, job_id: str = "job") -> str:
    return f"name: w\non: push\njobs:\n  {job_id}:\n    runs-on: ubuntu-latest\n    steps:\n{job_steps}"


def _step(name: str, run_body: str) -> str:
    indented = "\n".join(f"          {line}" for line in run_body.splitlines())
    return f"      - name: {name}\n        run: |\n{indented}\n"


def _run(tmp_path: Path) -> tuple[list[str], int]:
    """Point the workflow SCAN at tmp_path while leaving _REAL_ROOT (the NEED resolution's module
    lookup) pointed at the genuine repo -- fixtures invoke real, importable modules, so need
    resolution must read the real scripts/ tree regardless of where the fixture YAML lives."""
    with patch(f"{_MODULE}._workflow_shell_bodies._common.ROOT", tmp_path):
        return check_workflow_dependency_installs()


class TestInstallShapesAndPositions:
    """Pass paths: all three real install shapes, at both install positions."""

    def test_pip_install_dash_r_requirements_in_a_preceding_step(self, tmp_path: Path) -> None:
        steps = _step("Install deps", "pip install -r requirements.txt") + _step("Run probe", f"python -m {_NEEDS_INSTALL}")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 1

    def test_pip_install_pkgs_in_a_preceding_step(self, tmp_path: Path) -> None:
        steps = _step("Install deps", "pip install pyyaml pydantic") + _step("Run probe", f"python3 -m {_NEEDS_INSTALL}")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 1

    def test_the_install_script_in_a_preceding_step(self, tmp_path: Path) -> None:
        steps = _step("Install", "python3 -I scripts/ci/install_python.py light") + _step("Run", f"python -m {_NEEDS_INSTALL}")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        assert _run(tmp_path) == ([], 1)

    @pytest.mark.parametrize("call", ["uv", "lihgt", "$SET", "--venv=.venv light"])
    def test_a_script_call_that_names_no_set_of_packages_is_no_install(self, tmp_path: Path, call: str) -> None:
        steps = _step("Install", f"python3 -I scripts/ci/install_python.py {call}") + _step(
            "Run", f"python -m {_NEEDS_INSTALL}"
        )
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        assert len(_run(tmp_path)[0]) == 1

    def test_venv_shape_in_a_preceding_step(self, tmp_path: Path) -> None:
        steps = _step(
            "Activate venv",
            "python -m venv .venv\n.venv/bin/pip install --quiet --upgrade pip\n.venv/bin/pip install -r requirements.txt",
        ) + _step("Run probe", f".venv/bin/python -m {_NEEDS_INSTALL}")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 1

    def test_install_in_the_same_run_body_textually_before_the_invocation(self, tmp_path: Path) -> None:
        """reconcile.yml:264-265's shape: install and invoke in ONE step's run: block."""
        steps = _step(
            "Recheck",
            f"pip install boto3 requests\nOUT=$(python3 -m {_NEEDS_INSTALL})",
        )
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 1

    def test_stdlib_only_module_needs_no_install_anywhere(self, tmp_path: Path) -> None:
        """terraform-apply-sandbox.yml::apply-sandbox/::advisory-status shape: no install step at
        all, and no violation, because the invoked module's closure is stdlib-only."""
        steps = _step("Classify", f"python3 -m {_NO_INSTALL_NEEDED} --refusal")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 1


def test_the_failure_names_the_install_script(tmp_path: Path) -> None:
    """rec-8057: the advice is an install every other check accepts, never a bare pip line."""
    _write_workflow(tmp_path, "w.yml", _workflow(_step("Run probe", f"python -m {_NEEDS_INSTALL}")))
    ((violation,), _) = _run(tmp_path)
    assert "a set other than uv with `python3 -I scripts/ci/install_python.py [--venv .venv] SET`" in violation
    assert "pip install" not in violation


class TestRedCases:
    """Every red case calls check_workflow_dependency_installs() -- the real entrypoint."""

    def test_install_after_invoke_with_no_same_body_install_fails(self, tmp_path: Path) -> None:
        steps = _step("Run probe", f"python -m {_NEEDS_INSTALL}") + _step("Install deps (too late)", "pip install pyyaml")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        result = _run(tmp_path)
        assert result[0]
        violations, examined = result
        assert examined == 1
        assert len(violations) == 1
        assert "invokes scripts with no preceding install step" in violations[0]
        assert _NEEDS_INSTALL in violations[0]

    def test_install_in_a_different_job_fails(self, tmp_path: Path) -> None:
        text = (
            "name: w\non: push\njobs:\n"
            "  installer:\n    runs-on: ubuntu-latest\n    steps:\n" + _step("Install deps", "pip install pyyaml") + "\n"
            "  runner:\n    runs-on: ubuntu-latest\n    steps:\n" + _step("Run probe", f"python -m {_NEEDS_INSTALL}")
        )
        _write_workflow(tmp_path, "w.yml", text)
        violations, examined = _run(tmp_path)
        assert examined == 1
        assert len(violations) == 1
        assert "invokes scripts with no preceding install step" in violations[0]

    def test_no_install_at_all_fails(self, tmp_path: Path) -> None:
        steps = _step("Run probe", f"python -m {_NEEDS_INSTALL}")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert examined == 1
        assert len(violations) == 1
        assert "invokes scripts with no preceding install step" in violations[0]

    def test_permission_token_match_is_not_an_invocation(self, tmp_path: Path) -> None:
        """ci-rca.yml:464's shape: a `-m scripts.` lookalike inside a Bash(...) permission token
        nested in --allowedTools is a permission STRING, not an invocation. No install anywhere in
        this job, and no OTHER real invocation either -- if this were misdetected as an
        invocation, it would fail; the guard must find nothing to examine at all."""
        steps = _step(
            "Dispatch subagent",
            f'claude -p --allowedTools "Read,Bash(bin/venv-python -m {_NEEDS_INSTALL}:*)" || true',
        )
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 0

    def test_comment_only_install_text_does_not_suppress_the_violation(self, tmp_path: Path) -> None:
        """A `#`-comment merely MENTIONING install text is never executed -- it must not spoof the
        install scan and suppress a real, uninstalled invocation (code-review finding)."""
        steps = _step(
            "Run probe",
            f"# pip install pyyaml (not real, just a note)\npython -m {_NEEDS_INSTALL}",
        )
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        result = _run(tmp_path)
        assert result[0]
        violations, examined = result
        assert examined == 1
        assert len(violations) == 1
        assert "invokes scripts with no preceding install step" in violations[0]

    def test_disallowed_tools_value_is_also_excluded(self, tmp_path: Path) -> None:
        steps = _step(
            "Dispatch subagent",
            f'claude -p --disallowedTools "Bash(bin/venv-python -m {_NEEDS_INSTALL}:*)"',
        )
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 0


class TestWorkflowShapeEdgeCases:
    """Malformed / atypical workflow shapes the walk must tolerate, not just the well-formed
    fixtures above -- each is a distinct `continue` branch in _iter_job_steps."""

    def test_unparseable_yaml_is_skipped(self, tmp_path: Path) -> None:
        _write_workflow(tmp_path, "broken.yml", "jobs: [this is not\n  valid: yaml: at all")
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 0

    def test_workflow_with_no_jobs_mapping_is_skipped(self, tmp_path: Path) -> None:
        _write_workflow(tmp_path, "nojobs.yml", "name: w\non: push\n")
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 0

    def test_job_with_no_steps_list_is_skipped(self, tmp_path: Path) -> None:
        _write_workflow(tmp_path, "nosteps.yml", "name: w\non: push\njobs:\n  job:\n    runs-on: ubuntu-latest\n")
        violations, examined = _run(tmp_path)
        assert violations == []
        assert examined == 0


class TestBlankShellComments:
    """Direct unit coverage of the comment-blanking helper, including quote tracking."""

    def test_hash_outside_quotes_is_blanked_to_end_of_line(self) -> None:
        original = "echo hi # a comment\necho bye"
        out = _blank_shell_comments(original)
        assert "#" not in out.split("\n")[0]
        assert len(out) == len(original)
        assert out == "echo hi " + " " * len("# a comment") + "\necho bye"

    def test_hash_inside_single_quotes_is_preserved(self) -> None:
        out = _blank_shell_comments("echo 'not a # comment'")
        assert "#" in out
        assert out == "echo 'not a # comment'"

    def test_hash_inside_double_quotes_is_preserved(self) -> None:
        out = _blank_shell_comments('echo "not a # comment"')
        assert "#" in out
        assert out == 'echo "not a # comment"'


class TestNeedResolutionHelpers:
    """Direct unit coverage of the NEED predicate's helpers -- branches only reachable via a
    closure member that doesn't correspond to any real repo module or file."""

    def test_module_to_path_returns_none_for_an_unresolvable_module(self, tmp_path: Path) -> None:
        assert _module_to_path("scripts.this_module_does_not_exist_xyz", tmp_path) is None

    def test_top_level_third_party_roots_returns_empty_for_a_missing_file(self, tmp_path: Path) -> None:
        assert _top_level_third_party_roots(tmp_path / "absent.py") == frozenset()

    def test_top_level_third_party_roots_returns_empty_for_unparseable_source(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.py"
        bad.write_text("def broken(:\n", encoding="utf-8")
        assert _top_level_third_party_roots(bad) == frozenset()

    def test_top_level_third_party_roots_skips_relative_imports(self, tmp_path: Path) -> None:
        src = tmp_path / "rel.py"
        src.write_text("from . import sibling\nimport os\n", encoding="utf-8")
        assert _top_level_third_party_roots(src) == frozenset()

    def test_module_needs_third_party_is_false_for_a_module_outside_the_graph(self) -> None:
        assert _module_needs_third_party("scripts.this_module_does_not_exist_xyz") is False

    def test_modules_are_read_from_the_project_root(self, tmp_path: Path) -> None:
        project = make_fixture_project(tmp_path)
        declare_source_roots(project)
        source = project / Path(*_NO_INSTALL_NEEDED.split(".")).with_suffix(".py")
        source.parent.mkdir(parents=True)
        source.write_text("import yaml\n", encoding="utf-8")
        _module_needs_third_party.cache_clear()
        try:
            assert _module_needs_third_party(_NO_INSTALL_NEEDED) is False
            _module_needs_third_party.cache_clear()
            with use_project(project):
                assert _module_needs_third_party(_NO_INSTALL_NEEDED) is True
        finally:
            _module_needs_third_party.cache_clear()


class TestAccountingDeclaration:
    """Decision 170: examined()/skipped() on every reachable exit path, with a non-vacuous branch
    printing a literal distinct from the vacuous one (VP step 3's non-vacuity assertion)."""

    def test_examined_is_declared_on_a_real_corpus(self, tmp_path: Path) -> None:
        steps = _step("Run probe", f"python -m {_NEEDS_INSTALL}")
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        with patch(f"{_MODULE}._workflow_shell_bodies._common.ROOT", tmp_path):
            with registry.outcome_scope("validate_workflow_dependency_install"):
                failed: list[str] = []
                validate_workflow_dependency_install(failed)
        declaration = registry.pop_declaration()
        assert declaration is not None
        assert declaration.kind == "examined"
        assert declaration.count == 1
        assert failed

    def test_pass_branch_prints_a_distinct_message_and_declares_examined(self, tmp_path: Path, capsys) -> None:
        steps = _step("Install deps", "python3 -I scripts/ci/install_python.py light") + _step(
            "Run probe", f"python -m {_NEEDS_INSTALL}"
        )
        _write_workflow(tmp_path, "w.yml", _workflow(steps))
        _write_recorded_versions(tmp_path)
        with patch(f"{_MODULE}._workflow_shell_bodies._common.ROOT", tmp_path):
            with registry.outcome_scope("validate_workflow_dependency_install"):
                failed: list[str] = []
                validate_workflow_dependency_install(failed)
        declaration = registry.pop_declaration()
        assert declaration is not None
        assert declaration.count == 1
        assert failed == []
        out = capsys.readouterr().out
        assert "PASS: every third-party-needing invocation has a preceding same-job install" in out
        assert "dependency-install guard: enforced over 1 job(s)" in out

    def test_an_unrecorded_install_takes_the_pass_line_away(self, fixture_project: Path, capsys) -> None:  # noqa: F811
        steps = _step("Install deps", "pip install pyyaml -e packages/ontheloop-py") + _step(
            "Run probe", f"python -m {_NEEDS_INSTALL}"
        )
        _write_workflow(fixture_project, "w.yml", _workflow(steps))
        _write_recorded_versions(fixture_project)
        failed: list[str] = []
        validate_workflow_dependency_install(failed)
        out = capsys.readouterr().out
        assert len(failed) == 1 and ": pyyaml " in failed[0]
        assert "PASS:" not in out
        assert "dependency-install guard: enforced over 1 job(s)" in out

    def test_vacuous_branch_declares_zero_and_is_distinct(self, tmp_path: Path, capsys) -> None:
        (tmp_path / ".github" / "workflows").mkdir(parents=True)
        with patch(f"{_MODULE}._workflow_shell_bodies._common.ROOT", tmp_path):
            with registry.outcome_scope("validate_workflow_dependency_install"):
                failed: list[str] = []
                validate_workflow_dependency_install(failed)
        declaration = registry.pop_declaration()
        assert declaration is not None
        assert declaration.kind == "examined"
        assert declaration.count == 0
        assert not failed
        out = capsys.readouterr().out
        assert "no script-invoking job found" in out
        assert "dependency-install guard: enforced over" not in out


def test_a_job_that_imports_the_package_without_installing_it_fails(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """rec-6815: the registered check itself refuses the job, and passes once the install is of its own checkout."""
    run = _step("run", "python -m scripts.needs_package")
    _write_recorded_versions(fixture_project)
    declare_source_roots(fixture_project)
    (fixture_project / "scripts").mkdir()
    (fixture_project / "scripts" / "needs_package.py").write_text("import ontheloop.paths\n", encoding="utf-8")
    monkeypatch.setattr(_package_install, "_imports", _package_install._imports.__wrapped__)
    elsewhere = "python3 -I other/scripts/ci/install_python.py light"
    installed = "python3 -I scripts/ci/install_python.py light"
    results = {}
    for install in (elsewhere, installed):
        _write_workflow(fixture_project, "w.yml", _workflow(_step("install", install) + run))
        failed: list[str] = []
        validate_workflow_dependency_install(failed)
        results[install] = failed

    assert "imports the ontheloop package" in results[elsewhere][0]
    assert len(results[elsewhere]) == 1
    assert results[installed] == []


_COUNT_RE = re.compile(r"recorded package versions: enforced over (\d+) pip install\(s\)")
_ACTION = "runs:\n  using: composite\n  steps:\n    - shell: bash\n      run: {install}\n"


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".github/workflows/w.yml", _workflow(_step("install", "{install}"))),
        (".github/actions/a/action.yml", _ACTION),
        ("scripts/ci/x.sh", "#!/usr/bin/env bash\n{install}\n"),
    ],
    ids=["workflow", "composite-action", "scripts-ci-shell"],
)
def test_an_install_at_an_unrecorded_version_fails_the_check(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    path: str,
    text: str,
) -> None:
    """rec-7594: the registered check names the file and the package, on each surface, and passes the recorded form."""
    _write_recorded_versions(fixture_project)
    declare_source_roots(fixture_project)
    monkeypatch.setattr(_package_install, "_imports", _package_install._imports.__wrapped__)
    (fixture_project / ".github" / "workflows").mkdir(parents=True)
    (fixture_project / path).parent.mkdir(parents=True, exist_ok=True)
    results = {}
    for install in ("pip install requests", "python3 -I scripts/ci/install_python.py light"):
        (fixture_project / path).write_text(text.format(install=install), encoding="utf-8")
        failed: list[str] = []
        validate_workflow_dependency_install(failed)
        results[install] = failed
        assert _COUNT_RE.findall(capsys.readouterr().out) == ["1"]

    (violation,) = results["pip install requests"]
    assert violation.startswith(f"recorded package versions: {path}") and ": requests " in violation
    assert results["python3 -I scripts/ci/install_python.py light"] == []


_RECORD = "Name the package with == in a requirements file"


@pytest.mark.parametrize(
    ("path", "text", "gap", "remedy"),
    [
        ("scripts/ci/x.sh", "pip install requests\n", "requests", _RECORD),
        ("scripts/ci/x.sh", "pip install -r open.txt\n", "requests from open.txt", _RECORD),
        ("scripts/ci/x.sh", "pip install --upgrade pyyaml -c requirements.txt\n", "--upgrade", "write the install with"),
        ("scripts/ci/x.sh", "pip install -q\n", "an install that names no package", "write the install with"),
        ("scripts/ci/x.sh", "pip install -r absent.txt\n", "-r absent.txt", "give the path"),
        ("scripts/ci/x.sh", "pip install pyyaml -c open.txt -r requirements.txt\n", "-c open.txt", "whose every line is"),
        ("scripts/ci/x.sh", "pip install -r option.txt\n", "--pre in option.txt", "replace the line in that file"),
        ("scripts/ci/x.sh", "pip install -r path.txt\n", "./a.whl in path.txt", "replace the line in that file"),
        ("scripts/ci/x.sh", "pip install -e other\n", "-e other", "with `-e`"),
        (
            "scripts/ci/x.sh",
            'pip install -e "packages/ontheloop-py[absent]"\n',
            "-e packages/ontheloop-py[absent]",
            "with `-e`",
        ),
        (".github/workflows/w.yml", "jobs: [unclosed\n", "is not a file this check can read", "repair the file"),
    ],
)
def test_each_gap_kind_gets_its_own_remedy(
    fixture_project: Path,  # noqa: F811
    path: str,
    text: str,
    gap: str,
    remedy: str,
) -> None:
    """rec-7870: the registered check names the cause and what fixes it; the pin advice stands only where a pin would."""
    _write_recorded_versions(fixture_project)
    files = {"open.txt": "requests>=2\n", "option.txt": "--pre\n", "path.txt": "./a.whl\n", path: text}
    for name, body in files.items():
        (fixture_project / name).parent.mkdir(parents=True, exist_ok=True)
        (fixture_project / name).write_text(body, encoding="utf-8")
    failed: list[str] = []
    validate_workflow_dependency_install(failed)

    (violation,) = [line for line in failed if line.startswith("recorded package versions: ")]
    named, advice = violation.split(" -- ")
    assert path in named and gap in named
    assert remedy in advice
    assert (_RECORD in advice) == (remedy == _RECORD)


@pytest.fixture(scope="module")
def live_run() -> tuple[list[str], str]:
    """(violations, printed text) of one run of the registered check over this repository."""
    failed: list[str] = []
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        validate_workflow_dependency_install(failed)
    return failed, printed.getvalue()


def test_every_live_install_takes_a_recorded_version(live_run: tuple[list[str], str]) -> None:
    """rec-7594: the registered check reads the live installs; more than 50, so it cannot pass by finding none."""
    failed, printed = live_run
    (installs,) = _COUNT_RE.findall(printed)

    assert failed == []
    assert int(installs) > 50


def test_every_live_job_that_runs_moving_code_installs_the_package(live_run: tuple[list[str], str]) -> None:
    failed, _ = live_run
    assert failed == []


def test_the_telemetry_content_record_job_installs_the_package() -> None:
    """rec-7469: two merges crossed and this job lacked the install; its script reaches the package through imports."""
    path = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "deploy-telemetry-content.yml"
    steps = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["record"]["steps"]
    assert any(step.get("run") == "python3 -I scripts/ci/install_python.py light" for step in steps)


def test_every_pull_request_runs_the_check() -> None:
    """It follows imports through all of scripts/, so any script's new import can make a job need the package."""
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_workflow_dependency_install")
    assert entry.pre and entry.pre_globs is None


def test_ci_jobs_use_the_reviewed_installer() -> None:
    """rec-7473: uv installs every CI job's packages, through one script; only the verdict jobs keep their own pip line."""
    root = Path(__file__).resolve().parents[3]
    files = [*(root / ".github").glob("workflows/*.yml"), *(root / ".github" / "actions").rglob("action.yml")]
    text = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8") for path in files}
    pip_line = r"^[^#\n]*\bpip(?:3(?:\.\d+)?)?\s+install\b"
    assert {name for name, body in text.items() if re.search(pip_line, body, re.M)} == {
        ".github/workflows/persona-verdict.yml"
    }
    assert sum(body.count("scripts/ci/install_python.py") for body in text.values()) > 50
