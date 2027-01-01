"""scripts/checks/ci_guards/_package_install.py: a job that runs moved or moving code installs the ontheloop package."""

from __future__ import annotations

import tomllib
from pathlib import Path

import networkx as nx
import pytest

from scripts.checks import _common
from scripts.checks.ci_guards import _package_install as guard
from scripts.checks.deps.package_install import EXTRAS, PACKAGE
from scripts.ci import install_python
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project

MOVES = "scripts.checks.registry"
STAYS = "scripts.ci.convergence_classify"
E = "-e packages/ontheloop-py"
SCRIPT = "python3 -I scripts/ci/install_python.py"


def _job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *steps: str) -> list[str]:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    body = "".join(f"      - {step}\n" for step in steps)
    (workflows / "w.yml").write_text(
        f"on: push\njobs:\n  job:\n    steps:\n{body}  none: {{uses: ./x.yml}}\n", encoding="utf-8"
    )
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    violations, examined = guard.check_package_installs(lambda text: text)
    assert examined == 1
    return violations


@pytest.mark.parametrize(
    "steps",
    [
        [f"run: python -m {MOVES}"],
        [f"run: pip install pyyaml && python3 -m {MOVES}"],
        [f"run: python -u -m {MOVES}"],
        [f'run: python -m {MOVES} "{E}"'],
        ["run: python -m scripts.checks.hygiene.validate_first_party_packages"],
        ["run: python -m pytest tests/checks/ci_guards/test__package_install.py -q"],
        ["run: python -m pytest -q"],
        ["run: python -m scripts.ci.deploy_gate resolve --channel prod"],
        ['run: python3 "$GITHUB_WORKSPACE/scripts/checks/registry.py"'],
        [f'run: "python - <<X\\nfrom {MOVES} import resolve\\nX"'],
        [f"run: python -m {MOVES}", f"run: pip install {E}"],
        [f"run: pip install {E}", f'run: "python -m venv .venv\\n.venv/bin/python -m {MOVES}"'],
        [f'run: "python -m venv .venv\\n.venv/bin/pip install {E}"', f"run: python3 -m {MOVES}"],
        [f"{{if: a, run: pip install {E}}}", f"run: python -m {MOVES}"],
        ["run: python -m scripts.feedback_loop friction"],
        ['run: python3 "${{ github.workspace }}/scripts/checks/registry.py"'],
        ["run: python -m pytest tests/persona_hosts/conformance_suite.py -q"],
        ['run: "gate=scripts/checks/registry.py\\npython3 -I $gate"'],
        ["run: pip install ontheloop", f"run: python -m {MOVES}"],
        ["run: pip install packages/ontheloop-py", f"run: python -m {MOVES}"],
        ["run: pip install -e other/packages/ontheloop-py", f"run: python -m {MOVES}"],
        [f"run: pip install {E}", "run: pip install -e other/packages/ontheloop-py", f"run: python -m {MOVES}"],
        [f"run: pip install {E}", f"{{working-directory: other, run: pip install {E}}}", f"run: python -m {MOVES}"],
        [f"run: {SCRIPT} uv", f"run: python -m {MOVES}"],
        [f"run: {SCRIPT} $SET", f"run: python -m {MOVES}"],
        [f"run: {SCRIPT} --venv $DIR light", f"run: python -m {MOVES}"],
        [f"run: {SCRIPT} --venv=.venv light", f"run: python -m {MOVES}"],
        [f"run: {SCRIPT} light", f"run: .venv/bin/python -m venv .venv && .venv/bin/python -m {MOVES}"],
        [f"run: {SCRIPT} --venv .venv light", f"run: python3 -m {MOVES}"],
        ["run: python3 -I other/scripts/ci/install_python.py light", f"run: python -m {MOVES}"],
        [f"run: python -m {MOVES}", f"run: {SCRIPT} light"],
    ],
)
def test_a_missing_install_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[str]) -> None:
    (violation,) = _job(tmp_path, monkeypatch, *steps)

    assert ".github/workflows/w.yml::job::" in violation
    advice = "a set other than uv with scripts/ci/install_python.py [--venv .venv], which adds packages/ontheloop-py"
    assert advice in violation
    assert "-e packages/ontheloop-py" not in violation


@pytest.mark.parametrize(
    "steps",
    [
        [f"run: python -m {STAYS}"],
        ["run: python -m scripts.no_such_module"],
        ["run: python3 -m scripts.ci.deploy_gate freshness --channel prod"],
        ["run: python -m pytest tests/checks/ci_guards/test_validate_masked_errexit_steps_absent.py"],
        [f"run: pip install pyyaml -c requirements.txt {E}", f"run: python -m {MOVES}"],
        [f"run: pip install {E} && python -m {MOVES}"],
        [f'run: "python -m venv .venv\\n.venv/bin/pip install -r r.txt {E}\\nbin/venv-python -m {MOVES}"'],
        [f"run: python -m pip install {E}", f"run: bin/venv-python -m {MOVES}"],
        [f"{{if: a == 'b', run: pip install {E}}}", f"{{if: a == 'b' && c, run: python -m {MOVES}}}"],
        ["run: PYTHONPATH=.:packages/ontheloop-py/src python3 scripts/checks/registry.py"],
        ['run: PYTHONPATH="t:t/packages/ontheloop-py/src" python3 "t/scripts/checks/registry.py"'],
        ["run: python3 -I main/scripts/personas/run.py wake"],
        [f"run: PYTHONPATH={PACKAGE}/src python -m {MOVES}"],
        [f'run: "cd other\\nPYTHONPATH={PACKAGE}/src python -m {MOVES}"'],
        [f"{{working-directory: other, run: pip install {E} && python -m {MOVES}}}"],
        [f"run: pip install {E}", f'run: "(cd other && ls)\\npython -m {MOVES}"'],
        [f"run: pip install {E}", f'run: "cd other\\ncd $GITHUB_WORKSPACE\\npython -m {MOVES}"'],
        [f"run: pip install {E}", f'{{working-directory: "${{{{ github.workspace }}}}", run: python -m {MOVES}}}'],
        [f"run: {SCRIPT} light && python -m {MOVES}"],
        [f"run: {SCRIPT} --venv .venv runtime", f"run: .venv/bin/python -m {MOVES}"],
        [f"run: {SCRIPT} --venv '.venv' \"runtime\"", f"run: .venv/bin/python -m {MOVES}"],
        [f'run: "({SCRIPT} \\\\\\n light)"', f"run: python -m {MOVES}"],
        ["uses: actions/checkout@v7"],
        ["plain text"],
    ],
)
def test_an_installed_or_unneeded_package_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[str]) -> None:
    assert _job(tmp_path, monkeypatch, *steps) == []


@pytest.mark.parametrize(
    ("run", "named"),
    [
        (f"run: python -c 'import {MOVES}'", True),
        (f'run: "python -c \\\n  \\"from {MOVES} import resolve; resolve()\\""', True),
        (f"run: $PY -m {MOVES}", True),
        ("run: python3 $ROOT/scripts/checks/registry.py --flag", False),
        ("run: python3 ${ROOT:-x y}/scripts/checks/registry.py", True),
        ("run: python3 -c 'import json; print(1)' && git diff scripts/validate.py", False),
        (f"run: python -m build . && python -m {STAYS}", False),
    ],
)
def test_a_start_the_check_cannot_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: str, named: bool
) -> None:
    refused = [v for v in _job(tmp_path, monkeypatch, f"run: pip install {E}", run) if "does not read" in v]
    assert len(refused) == named


def test_a_workflow_that_does_not_parse_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "w.yml").write_text("on: [push\n", encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)

    ((violation,), examined) = guard.check_package_installs(str)

    assert ".github/workflows/w.yml does not parse" in violation
    assert examined == 0


@pytest.mark.parametrize(
    ("caller", "inner", "gaps"),
    [("", "", 0), ("a", "", 1), ("", "b", 1), ("a", "b", 1)],
)
def test_an_install_in_a_local_action_serves_the_later_steps_of_its_own_condition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caller: str, inner: str, gaps: int
) -> None:
    action = tmp_path / ".github" / "actions" / "act" / "action.yml"
    action.parent.mkdir(parents=True)
    action.write_text(f"runs:\n  steps:\n    - if: '{inner}'\n      run: pip install {E}\n", encoding="utf-8")
    use = f"{{if: '{caller}', uses: ./.github/actions/act}}"
    both = " && ".join(filter(None, (caller, inner)))

    assert len(_job(tmp_path, monkeypatch, use, f"run: python -m {MOVES}")) == gaps
    assert _job(tmp_path, monkeypatch, use, f"{{if: '{both}', run: python -m {MOVES}}}") == []


@pytest.mark.parametrize(
    ("step", "place"),
    [
        ("run: PYTHONPATH=other python3 other/scripts/checks/registry.py", "other"),
        (f"run: PYTHONPATH=other:{PACKAGE}/src python3 other/scripts/checks/registry.py", "other"),
        (f'run: "git worktree add ../recorded abc\\ncd ../recorded\\npython -m {MOVES}"', "../recorded"),
        (f"run: (cd other && python -m {MOVES})", "other"),
        (f"{{working-directory: other, run: python -m {MOVES}}}", "other"),
        (f"{{working-directory: other, run: PYTHONPATH=$GITHUB_WORKSPACE/{PACKAGE}/src python -m {MOVES}}}", "other"),
        ("run: cd other && bash scripts/ci/run_it.sh", "other"),
        ("{uses: ./.github/actions/act, with: {where: other}}", "other"),
    ],
)
def test_code_of_another_checkout_needs_that_checkouts_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, place: str
) -> None:
    script = tmp_path / "scripts" / "ci" / "run_it.sh"
    script.parent.mkdir(parents=True)
    script.write_text(f"python -m {MOVES}\n", encoding="utf-8")
    action = tmp_path / ".github" / "actions" / "act" / "action.yml"
    action.parent.mkdir(parents=True)
    action.write_text(
        "inputs:\n  where: {default: .}\n  none:\nruns:\n  steps:\n"
        f"    - {{working-directory: '${{{{ inputs.where }}}}', run: python -m {MOVES}}}\n",
        encoding="utf-8",
    )

    (violation,) = _job(tmp_path, monkeypatch, f"run: pip install {E}", "uses: ./.github/actions/act", step)

    assert f"of another checkout ({place})" in violation
    assert f"Put `{place}/{PACKAGE}/src` on that command's PYTHONPATH" in violation


@pytest.mark.parametrize(
    "start",
    [
        "bash scripts/ci/run_it.sh",
        "bash -e -x scripts/ci/run_it.sh",
        'bash "$GITHUB_WORKSPACE/scripts/ci/run_it.sh"',
        'bash "${GITHUB_WORKSPACE}/scripts/ci/run_it.sh"',
        "bash ${{ github.workspace }}/scripts/ci/run_it.sh",
        "bash ./scripts/ci/run_it.sh",
        "source scripts/ci/run_it.sh",
        ". scripts/ci/run_it.sh",
        "./scripts/ci/run_it.sh --flag",
        "true && scripts/ci/run_it.sh",
        '"$GITHUB_WORKSPACE/scripts/ci/run_it.sh"',
    ],
)
def test_every_way_of_starting_a_shell_file_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, start: str) -> None:
    script = tmp_path / "scripts" / "ci" / "run_it.sh"
    script.parent.mkdir(parents=True)
    script.write_text(f"python -m {MOVES}\n", encoding="utf-8")
    step = "run: |\n          " + start

    assert len(_job(tmp_path, monkeypatch, step)) == 1
    assert _job(tmp_path, monkeypatch, f"run: pip install {E}", step) == []


def test_a_shell_script_and_a_local_action_are_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "scripts" / "ci" / "run_it.sh"
    script.parent.mkdir(parents=True)
    script.write_text(f"python -m {MOVES}\n", encoding="utf-8")
    script.with_name("odd.sh").write_text(f"$PY -m {MOVES}\n", encoding="utf-8")
    action = tmp_path / ".github" / "actions" / "act" / "action.yml"
    action.parent.mkdir(parents=True)
    action.write_text(f"runs:\n  steps:\n    - run: python -m {MOVES}\n", encoding="utf-8")

    violations = _job(
        tmp_path,
        monkeypatch,
        "run: bash scripts/ci/run_it.sh",
        "run: bash scripts/ci/odd.sh",
        "run: bash scripts/ci/absent.sh",
        "uses: ./tool/.github/actions/act",
        "uses: ./.github/actions/absent",
    )

    assert len(violations) == 3


@pytest.mark.parametrize(
    ("text", "needs"),
    [
        ("import ontheloop.paths\n", True),
        ("def f():\n    from ontheloop import x\n", True),
        ('import importlib\nimportlib.import_module("ontheloop.checks")\n', True),
        ('import importlib\nimportlib.import_module("scripts.decisions_md")\n', True),
        ("import importlib\nfrom . import y\nimportlib.import_module(y)\n", False),
        ('import importlib\nimportlib.import_module(f"scripts.decisi{y}")\n', True),
        ('import importlib\nimportlib.import_module(f"scripts.other.{y}")\n', False),
        ('import importlib\nimportlib.import_module(f"{y}.paths")\n', False),
        ('import sys\nCOMMAND = [sys.executable, "-m", "scripts.decisions_md", "x"]\n', True),
        ('import sys\nCOMMAND = (sys.executable, "-m", "pytest", "scripts.decisions_md")\n', False),
    ],
)
def test_a_module_needs_the_package_through_any_import_it_makes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, needs: bool
) -> None:
    root = make_fixture_project(tmp_path)
    source = root / "scripts" / "moved.py"
    source.parent.mkdir()
    source.write_text(text, encoding="utf-8")
    graph = nx.DiGraph([("scripts.moved", "scripts.gone")])
    graph.add_node("scripts.decisions_md")
    monkeypatch.setattr(guard, "_imports", lambda: graph)

    with use_project(root):
        assert guard.uses_package.__wrapped__("scripts.moved") is needs


def test_a_launcher_that_stops_adding_the_package_source_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = "scripts.personas.run"
    copy = tmp_path / "run.py"
    text = (_common.ROOT / "scripts/personas/run.py").read_text(encoding="utf-8")
    copy.write_text(text.replace(f"{PACKAGE}/src", "elsewhere"), encoding="utf-8")
    real = guard._module_file
    monkeypatch.setattr(guard, "_module_file", lambda module: copy if module == launcher else real(module))

    (violation,) = _job(tmp_path, monkeypatch, "run: python3 -I main/scripts/personas/run.py wake")

    assert f"runs {launcher} of another checkout (main)" in violation


def test_a_workflow_without_jobs_is_not_examined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "w.yml").write_text("on: push\n", encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)

    assert guard.check_package_installs(str) == ([], 0)


def test_every_moving_entry_is_still_a_module() -> None:
    assert [name for name in guard.MOVING if guard._module_file(name) is None] == []


def test_every_install_beside_the_requirements_files_names_both_extras() -> None:
    lines = [
        line.strip()
        for path in sorted((_common.ROOT / ".github" / "workflows").glob("*.yml"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if "pip install" in line and "-r requirements" in line and PACKAGE in line
    ]
    assert lines
    assert [line for line in lines if f'-e "{PACKAGE}{EXTRAS}"' not in line] == []


def test_every_set_with_a_requirements_file_records_what_both_extras_need() -> None:
    project = tomllib.loads((_common.ROOT / PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    needs = [need for extra in EXTRAS.strip("[]").split(",") for need in project["optional-dependencies"][extra]]
    assert needs
    for name, chosen in install_python.SETS.items():
        locked = "".join((_common.ROOT / file).read_text(encoding="utf-8") for file in chosen.files)
        missing = [need for need in needs if f"\n{install_python.pinned(need, _common.ROOT)}" not in locked]
        assert not chosen.files or missing == [], name


def test_a_run_that_is_not_text_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (violation,) = _job(tmp_path, monkeypatch, f"run: [python -m {MOVES}]")

    assert ".github/workflows/w.yml::job::" in violation
