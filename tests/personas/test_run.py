"""The entry point: main's root first on sys.path, no snapshot path, and each verb's imports match its job's install."""

from __future__ import annotations

import ast
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.personas import run

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_SOURCE = ROOT / "packages/ontheloop-py/src"  # run.py puts it on sys.path; the verdict jobs install no package
PIN_ENV = "OTL_PROJECT_ROOT"
STDLIB = set(sys.stdlib_module_names)
APP_TOKEN_ALLOWED = {"boto3", "botocore", "jwt", "cryptography", "yaml", "src"}
INFERENCE_SMOKE_ALLOWED = {"boto3", "botocore", "yaml", "litellm", "src"}
ALLOWED = {
    "resolve_pr": {"yaml"},
    "route": {"yaml", "pydantic"},
    "snapshot": {"yaml"},
    "override": {"yaml"},
    "materialise": {"yaml", "pydantic"},
    "review_context": {"yaml", "pydantic"},
    "execute": {"yaml"},
    "keyed_sequence": set(),
    "keyed_run": {"boto3", "botocore", "jsonschema", "yaml", "src"},
    "keyed_reads": set(),
    "transcript_stage": {"boto3", "botocore", "jsonschema", "yaml", "src"},
    "post_verdict": {"yaml", "jsonschema", "pydantic", *APP_TOKEN_ALLOWED},
    "gate_check": {"yaml"},
    "verdict_poster": {*APP_TOKEN_ALLOWED},
    "app_token": APP_TOKEN_ALLOWED,
    "wake": {"yaml"},
    "egress_probe": set(),
    "egress_self_check": set(),
    "egress_control": {"yaml"},
    "egress_floor": set(),
    "egress_floor_container": set(),
    "egress_container_control": set(),
    "egress_revert_drill": set(),
    "egress_revert_drill_control": set(),
    "egress_fail_closed": set(),
    "egress_fail_closed_verdict": set(),
    "key_refusal": set(),
    "oidc_assume": set(),
    "inference_smoke": INFERENCE_SMOKE_ALLOWED,
}


@pytest.fixture
def checkout_project() -> None:
    """No project is named here, in place of the folder's own fixture: these tests prove that run.main names it."""


@pytest.fixture(autouse=True)
def _undo_project_root_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    # setenv then delenv: a bare delenv of an absent key records nothing, so main()'s pin would leak to later tests.
    monkeypatch.setenv(PIN_ENV, "unset")
    monkeypatch.delenv(PIN_ENV)


def test_main_pins_project_root_to_main_checkout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from scripts import paths

    decoy = tmp_path / "decoy"
    marker = decoy / "docs" / "contracts" / "project-configuration.yaml"
    marker.parent.mkdir(parents=True)
    marker.write_text("files: {}\n", encoding="utf-8")
    monkeypatch.chdir(decoy)
    monkeypatch.setenv(PIN_ENV, str(tmp_path / "elsewhere"))
    seen: list[Path] = []

    def verb_main(argv: object) -> int:
        seen.append(paths.current().project_root)
        return 0

    monkeypatch.setattr(run.importlib, "import_module", lambda name: type("M", (), {"main": staticmethod(verb_main)}))
    assert run.main(["post"]) == 0
    assert seen == [run.ROOT]


def test_pinned_env_name_matches_resolver() -> None:
    from scripts import paths

    assert PIN_ENV == paths.ENV_VAR
    assert f'os.environ["{paths.ENV_VAR}"]' in Path(run.__file__).read_text(encoding="utf-8")


def test_main_root_is_derived_from_the_file_and_goes_first(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "path", ["/elsewhere", str(ROOT)])
    monkeypatch.chdir(tmp_path)
    called: list[str] = []
    monkeypatch.setattr(
        run.importlib, "import_module", lambda name: type("M", (), {"main": staticmethod(lambda a: called.append(name) or 0)})
    )
    assert run.main(["post"]) == 0
    assert sys.path[0] == str(ROOT) and called == ["scripts.personas.verdict_poster"]
    assert sys.path.count(str(ROOT)) == 1


def test_a_verb_finds_the_main_checkouts_package_from_an_isolated_start(tmp_path: Path) -> None:
    # As the verdict jobs start it: -I, no package installed (-S), another working directory. The root ontheloop/ content
    # folder alone would import as an empty namespace package, whose origin is None.
    main = tmp_path / "main"
    package = main / "packages/ontheloop-py/src/ontheloop/__init__.py"
    verb = "import ontheloop\n\n\ndef main(argv):\n    print(ontheloop.__spec__.origin)\n    return 0\n"
    files = {
        main / "ontheloop/project.yaml": "",
        package: "",
        main / "scripts/__init__.py": "",
        main / "scripts/personas/__init__.py": "",
        main / "scripts/personas/run.py": Path(run.__file__).read_text(encoding="utf-8"),
        main / "scripts/personas/wake.py": verb,
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    command = [sys.executable, "-I", "-S", str(main / "scripts/personas/run.py"), "wake"]
    env = {"PERSONA_SNAPSHOT": str(tmp_path / "snapshot")}
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8")
    assert (result.returncode, result.stdout.strip()) == (0, str(package)), result.stderr


def test_override_render_verb_dispatches_to_override_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    called: list[str] = []
    monkeypatch.setattr(
        run.importlib, "import_module", lambda name: type("M", (), {"main": staticmethod(lambda a: called.append(name) or 0)})
    )
    assert run.main(["override-render"]) == 0 and called == ["scripts.personas.override"]


def test_keyed_sequence_verb_dispatches_to_keyed_sequence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    called: list[str] = []
    monkeypatch.setattr(
        run.importlib, "import_module", lambda name: type("M", (), {"main": staticmethod(lambda a: called.append(name) or 0)})
    )
    assert run.main(["keyed-sequence"]) == 0 and called == ["scripts.personas.keyed_sequence"]


def test_unknown_verb_exits_2() -> None:
    assert run.main(["nope"]) == 2
    assert run.main([]) == 2


def test_snapshot_on_the_path_exits_3_before_any_import(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    snap = tmp_path / "snap"
    (snap / "pkg").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_SNAPSHOT", str(snap))
    monkeypatch.setattr(sys, "path", [str(ROOT), str(snap / "pkg")])
    monkeypatch.setattr(run.importlib, "import_module", lambda name: (_ for _ in ()).throw(AssertionError(name)))
    assert run.main(["resolve"]) == 3


def test_snapshot_not_on_the_path_is_fine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert run.snapshot_on_path(["", "/usr/lib"], str(tmp_path / "snap")) is None
    assert run.snapshot_on_path(["/x"], None) is None
    assert run.snapshot_on_path([str(tmp_path / "snap")], str(tmp_path / "snap")) is not None


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
            out.update(f"{node.module}.{a.name}" for a in node.names)
    return out


def _closure(module: str, seen: set[str]) -> set[str]:
    external: set[str] = set()
    path = ROOT / (module.replace(".", "/") + ".py")
    if module.split(".")[0] == "ontheloop":
        base = PACKAGE_SOURCE.joinpath(*module.split("."))
        path = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
    if module in seen or not path.exists():
        return external
    seen.add(module)
    for name in _imports(path):
        top = name.split(".")[0]
        if top in ("scripts", "ontheloop"):
            external |= _closure(name, seen)
        elif top not in STDLIB and top != "__future__":
            external.add(top)
    return external


@pytest.mark.parametrize("verb", sorted(ALLOWED))
def test_import_closure_matches_the_jobs_install(verb: str) -> None:
    assert _closure(f"scripts.personas.{verb}", set()) <= ALLOWED[verb]


def test_run_itself_is_stdlib_only_at_import() -> None:
    assert {n.split(".")[0] for n in _imports(ROOT / "scripts/personas/run.py")} <= STDLIB | {"__future__"}


@pytest.mark.parametrize(
    ("verb", "module"),
    [
        ("egress-probe", "egress_probe"),
        ("egress-self-check", "egress_self_check"),
        ("egress-control", "egress_control"),
        ("egress-floor", "egress_floor"),
        ("egress-floor-container", "egress_floor_container"),
        ("egress-container-control", "egress_container_control"),
        ("egress-revert-drill", "egress_revert_drill"),
        ("egress-revert-drill-control", "egress_revert_drill_control"),
        ("egress-fail-closed", "egress_fail_closed"),
        ("egress-fail-closed-verdict", "egress_fail_closed_verdict"),
        ("inference-smoke", "inference_smoke"),
        ("key-refusal", "key_refusal"),
    ],
)
def test_egress_verbs_dispatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, verb: str, module: str) -> None:
    monkeypatch.chdir(tmp_path)
    called: list[str] = []
    monkeypatch.setattr(
        run.importlib, "import_module", lambda name: type("M", (), {"main": staticmethod(lambda a: called.append(name) or 0)})
    )
    assert run.main([verb]) == 0 and called == [f"scripts.personas.{module}"]


def test_inference_smoke_imports_come_from_the_pinned_persona_distributions() -> None:
    pins = {
        line.split("==")[0].strip().lower()
        for line in (ROOT / "docker/persona/requirements-persona.txt").read_text(encoding="utf-8").splitlines()
        if "==" in line and not line.startswith((" ", "#"))
    }
    dist = {"boto3": "boto3", "botocore": "botocore", "litellm": "litellm", "yaml": "pyyaml"}
    for name in INFERENCE_SMOKE_ALLOWED - {"src"}:
        assert dist[name] in pins, name


def test_a_verb_may_name_a_function_other_than_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    called: list[str] = []
    module = type(
        "M", (), {"main": staticmethod(lambda a: 9), "request_main": staticmethod(lambda a: called.append("request") or 0)}
    )
    monkeypatch.setattr(run.importlib, "import_module", lambda name: module)
    assert run.VERBS["egress-container-request"] == "egress_container_control:request_main"
    assert run.main(["egress-container-request"]) == 0 and called == ["request"]


def test_verbs_name_the_keyed_run_and_not_execute() -> None:
    assert run.VERBS["persona-request"] == "keyed_run:request_main"
    assert run.VERBS["persona-record"] == "transcript_stage:record_main"
    assert "execute" not in run.VERBS


def test_the_placement_rerun_verb_is_retired() -> None:
    assert run.main(["placement-rerun"]) == 2
    assert not (ROOT / "scripts/personas/placement_rerun.py").exists()
    assert not (ROOT / ".github/workflows/persona-placement-rerun.yml").exists()


_PREPARE_PROBE = """
import importlib.abc, importlib.metadata as md, sys
allowed = {name.lower().replace("_", "-") for name in sys.argv[2:]}
tops = {top for top, dists in md.packages_distributions().items() if {d.lower().replace("_", "-") for d in dists} & allowed}
class Only(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        top = name.split(".")[0]
        if top in sys.stdlib_module_names or top.startswith("_") or top in tops or top in ("scripts", "src", "ontheloop"):
            return None
        raise ModuleNotFoundError(f"No module named {name!r}: the prepare job does not install it")
sys.meta_path.insert(0, Only())
sys.path.insert(0, sys.argv[1])
from scripts.personas import resolve_pr
print(resolve_pr.trusted_plan_reviewer().__name__)
"""


def _prepare_job_installs() -> list[str]:
    steps = yaml.safe_load((ROOT / ".github/workflows/persona-verdict.yml").read_text(encoding="utf-8"))["jobs"]["prepare"][
        "steps"
    ]
    (line,) = [str(s["run"]) for s in steps if s.get("name") == "Install dependencies"]
    words = shlex.split(line)
    assert "--no-deps" in words  # so the file's packages are the whole install, with nothing pulled in by them
    named = ROOT / words[words.index("-r") + 1].removeprefix("$GITHUB_WORKSPACE/main/")
    return re.findall(r"^([A-Za-z0-9_.-]+)==", named.read_text(encoding="utf-8"), re.M)


def test_trusted_plan_reviewer_imports_with_the_prepare_job_installs() -> None:
    """resolve and materialise load the reviewer's bound module in the prepare job, which installs only what its step names."""
    installs = _prepare_job_installs()
    assert installs and all(re.fullmatch(r"[A-Za-z0-9_.-]+", name) for name in installs)
    done = subprocess.run(
        [sys.executable, "-c", _PREPARE_PROBE, str(ROOT), *installs],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={k: v for k, v in os.environ.items() if k != "GITHUB_WORKSPACE"} | {PIN_ENV: str(ROOT)},
    )
    assert done.returncode == 0, done.stderr[-600:]
    assert done.stdout.strip() == "scripts.personas.terraform_review.builder"
