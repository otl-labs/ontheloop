"""The ontheloop-package half of the dependency-install guard (Decision 292 cl.3, rec-6815).

Code moves from scripts.* into the ontheloop package. A job that runs such code without the package fails far from the
cause: the root ontheloop/ content folder binds as an empty namespace package. So every invocation whose first-party
import closure reaches moved or moving code must find the package from the SAME checkout and the SAME interpreter:
either a set other than uv of scripts/ci/install_python.py or `-e packages/ontheloop-py` in a pip install, at or before
it, or, for a step that already runs a second checkout through PYTHONPATH, that checkout's packages/ontheloop-py/src on
the same PYTHONPATH. scripts/personas/run.py, started under `python -I`, puts its own checkout's on sys.path itself.

Read: `-m scripts.X` (a package runs its __main__), `-m pytest`, a scripts/ file path, a heredoc's `from scripts.X import`,
a scripts/ci/*.sh it starts, and the run: bodies of a local composite action, whose install also serves the job's later steps.
Any other start that names scripts code (`python -c`, an interpreter held in a variable) is a violation of its own, and so
is a workflow that does not parse: what the check cannot read, it refuses.
"""

from __future__ import annotations

import ast
import functools
import posixpath
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from scripts import dependency_graph
from scripts.checks import _common
from scripts.checks.ci_guards import _workflow_shell_bodies
from scripts.checks.deps.package_install import PACKAGE
from scripts.ci.recorded_versions import INSTALLED_RE
from scripts.paths import current

# Packages the split of rec-5593 moves next (rec-6817, rec-6818, rec-6819). Each move deletes its own entry: from then on
# the old path imports ontheloop, which _uses_package sees by itself.
MOVING: tuple[str, ...] = ("scripts.decisions_md", "scripts.paths")

_PYTHON = r"(?P<py>[^\s\"'=|(]*(?:bin/venv-python|\.venv/bin/python|\bpython3?))\"?"
_RUN_RE = re.compile(
    _PYTHON + r"(?:\s+-[A-Zu]+)*\s+(?:-m\s+(?P<module>scripts(?:\.\w+)+|pytest)|"
    r"\"?(?P<tree>[^\s\"]*/)?(?P<file>scripts/[\w/]+)\.py)"
)
# gate="$GITHUB_WORKSPACE/scripts/ci/x.py", started later as `python3 "$gate"`: the assignment counts as the start.
_FILE_IN_VARIABLE_RE = re.compile(r"^[ \t]*\w+=\"?(?P<tree>[^\s\"]*/)?(?P<file>scripts/[\w/]+)\.py\b", re.MULTILINE)
# deploy_gate's freshness runs on the runner's bare python3 and imports the standard library only (its own docstring).
_STDLIB_COMMAND_RE = re.compile(r"scripts\.ci\.deploy_gate freshness\b")
_PYTEST_FILE_RE = re.compile(r"\s(tests/[\w/]+)\.py")
_ROOT_TREES = ("", "$GITHUB_WORKSPACE/", "${GITHUB_WORKSPACE}/")
_PYTHON_RE = re.compile(_PYTHON + r"[ \t]")
# A start the patterns above do not read, yet whose own command names scripts code.
_UNREAD_RE = re.compile(
    r"-m\s+scripts\.\w+|"
    + _PYTHON
    + r"(?:\s|\\\n)+(?:-c(?:\s|\\\n)+(?P<quote>[\"'])(?P<code>.*?)(?P=quote)|(?P<rest>[^\n;&|]*))",
    re.DOTALL,
)
_SCRIPTS_RE = re.compile(r"\bscripts[./]\w")
_WORKSPACE_RE = re.compile(r"\$\{\{\s*github\.workspace\s*\}\}")
_HEREDOC_IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+(scripts(?:\.\w+)+)", re.MULTILINE)
# This checkout's shell file: handed to bash, sourced, or run by its path at the start of a command.
_SHELL_RE = re.compile(
    r"(?:\b(?:bash|source)(?:[ \t]+-\w+)*[ \t]+|(?:^|[;&|(])[ \t]*(?:\.[ \t]+)?)"
    r"\"?(?:\$\{?GITHUB_WORKSPACE\}?/|\./)?(?P<file>scripts/ci/\w+\.sh)",
    re.MULTILINE,
)
_CD_RE = re.compile(r"(?:^|(?P<shell>\()|[;&|])[ \t]*cd[ \t]+\"?(?P<to>[^\s\";&|)]+)", re.MULTILINE)
_INPUT_RE = re.compile(r"\$\{\{\s*inputs\.([\w-]+)\s*\}\}")
_INSTALL_RE = re.compile(r"(?P<pip>\S*pip)\"?\s+install\b[^\n;&|]*\s-e\s+\"?(?P<tree>[^\s\"]*/)?" + re.escape(PACKAGE) + r"\b")
# Finds the package itself: `python -I` ignores PYTHONPATH and the verdict jobs install nothing, so it puts its own
# checkout's package source on sys.path. Named, so that another such launcher is a reviewed edit (Decision 292 cl.3).
_LAUNCHER = "scripts.personas.run"
_ACTION_RE = re.compile(r"^\./(?P<tree>[^\s]*/)?(?P<action>\.github/actions/[\w-]+)$")


_CREATES_VENV_RE = re.compile(r"""--venv\s+["']?\.venv(?=["'\s;&|)]|$)""")

_MISSING = (
    "runs {module}, which imports the ontheloop package, and the job does not install it for that interpreter. "
    f"Install a set other than uv with scripts/ci/install_python.py [--venv .venv], which adds {PACKAGE}."
)
_ELSEWHERE = (
    "runs {module} of another checkout ({place}), which imports the ontheloop package, and gets none from that checkout. "
    f"Put `{{place}}/{PACKAGE}/src` on that command's PYTHONPATH."
)
_UNREADABLE = "starts scripts code in a form this check does not read. Use `python -m scripts.X`."


@dataclass(frozen=True)
class Body:
    """One shell body of a job, in run order; `condition` is the step's `if:`, `place` its working directory."""

    step: str
    text: str
    condition: str
    place: str


@dataclass(frozen=True)
class Need:
    """One Python start. `place`: the checkout its code is in. `on_path`: its PYTHONPATH carries that checkout's package."""

    position: int
    module: str
    venv: bool = False
    on_path: bool = False
    place: str = ""


def _module_file(module: str) -> Path | None:
    base = current().project_root.joinpath(*module.split("."))
    return next((path for path in (base.with_suffix(".py"), base / "__init__.py") if path.is_file()), None)


@functools.lru_cache(maxsize=1)
def _imports() -> Any:
    return dependency_graph.import_subgraph(dependency_graph.build_graph())


def _by_name(node: ast.AST) -> Iterator[str]:
    """import_module(f"scripts.pkg.{name}") may load any module of scripts.pkg; ["-m", "scripts.x"] starts that module."""
    if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("import_module") and node.args:
        first = node.args[0]
        prefix = first.values[0] if isinstance(first, ast.JoinedStr) and first.values else None
        if isinstance(prefix, ast.Constant) and str(prefix.value).startswith("scripts."):
            yield from (member for member in _imports() if member.startswith(str(prefix.value)))
    if isinstance(node, ast.List | ast.Tuple):
        items = [item.value if isinstance(item, ast.Constant) else None for item in node.elts]
        for flag, module in zip(items, items[1:], strict=False):
            if flag == "-m" and str(module).startswith("scripts."):
                yield _started(str(module))


def _started(module: str) -> str:
    return f"{module}.__main__" if _module_file(f"{module}.__main__") else module


def _finds_package_itself(module: str) -> bool:
    """Whether this is the launcher and it still names the package source it puts on sys.path."""
    path = _module_file(module) if module == _LAUNCHER else None
    nodes = ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if path is not None else ()
    return any(isinstance(node, ast.Constant) and node.value == f"{PACKAGE}/src" for node in nodes)


@functools.lru_cache(maxsize=None)
def _own_imports(path: Path) -> tuple[bool, tuple[str, ...]]:
    """(imports ontheloop, first-party modules one file loads or starts by name, in the forms _by_name reads)."""
    uses = False
    named: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        named.extend(_by_name(node))
        names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names = [node.module]
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("import_module"):
            names = [arg.value for arg in node.args[:1] if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
            named.extend(names)
        uses = uses or any(name.split(".", 1)[0] == "ontheloop" for name in names)
    return uses, tuple(named)


@functools.lru_cache(maxsize=None)
def uses_package(module: str) -> bool:
    """Whether running `module` imports ontheloop, now or once a MOVING package has moved; an unnamed pytest run does."""
    if module == "pytest":
        return True
    graph = _imports()
    seen: set[str] = set()
    pending = [module]
    while pending:
        member = pending.pop()
        if member in seen or member not in graph:
            continue
        seen.add(member)
        if any(member == moving or member.startswith(f"{moving}.") for moving in MOVING):
            return True
        pending.append(member.rpartition(".")[0])
        path = _module_file(member)
        uses, named = _own_imports(path) if path is not None else (False, ())
        if uses:
            return True
        pending.extend([*graph.successors(member), *named])
    return False


def _at(base: str, path: str) -> str:
    """Where `path`, read from the directory `base`, points; "" is the job's own checkout."""
    for prefix in _ROOT_TREES[1:]:
        if path == prefix[:-1] or path.startswith(prefix):
            base, path = "", path[len(prefix) :]
    place = posixpath.normpath(path if path.startswith(("/", "$")) else posixpath.join(base, path))
    return "" if place == "." else place


def _directory(text: str, position: int, base: str) -> str:
    """The directory a command at `position` runs in: `base`, moved by each `cd` before it whose subshell is still open."""
    for match in _CD_RE.finditer(text, 0, position):
        if not (match["shell"] and ")" in text[match.end() : position]):
            base = _at(base, match["to"])
    return base


def _on_path(text: str, start: int, directory: str, place: str) -> bool:
    line = text[text.rfind("\n", 0, start) + 1 : start]
    entries = [entry for value in re.findall(r"PYTHONPATH=\"?([^\s\"]+)", line)[-1:] for entry in value.split(":")]
    return posixpath.join(place, PACKAGE, "src") in [_at(directory, entry) for entry in entries]


def _module(match: re.Match[str], text: str) -> str:
    if match["module"] != "pytest":
        name = match["module"] or match["file"].replace("/", ".")
        return _started(name) if match["module"] else name
    named = _PYTEST_FILE_RE.search(text.split("\n", 1)[0])
    return named[1].replace("/", ".") if named else "pytest"


def _python_needs(text: str, base: str) -> Iterator[Need]:
    for match in _RUN_RE.finditer(text):
        if _STDLIB_COMMAND_RE.match(text, match.start("module")):
            continue
        directory = _directory(text, match.start(), base)
        place = _at(directory, match["tree"] or "")
        yield Need(
            match.start(),
            _module(match, text[match.end() :]),
            _is_venv(match["py"]),
            _on_path(text, match.start(), directory, place),
            place,
        )
    for match in _FILE_IN_VARIABLE_RE.finditer(text):
        place = _at(_directory(text, match.start(), base), match["tree"] or "")
        yield Need(match.start(), match["file"].replace("/", "."), place=place)
    if "<<" in text:
        venv = any(_is_venv(match["py"]) for match in _PYTHON_RE.finditer(text))
        for imported in _HEREDOC_IMPORT_RE.finditer(text):
            yield Need(imported.start(), imported[1], venv, place=_directory(text, imported.start(), base))


def _unread(text: str) -> bool:
    read = [match.span() for match in _RUN_RE.finditer(text)]
    for match in _UNREAD_RE.finditer(text):
        if any(start < match.end() and match.start() < end for start, end in read):
            continue
        named = match[0] if match["py"] is None else match["code"] or match["rest"] or ""
        if _SCRIPTS_RE.search(named):
            return True
    return False


def _needs(text: str, base: str, root: Path, blank: Callable[[str], str]) -> Iterator[Need]:
    yield from _python_needs(text, base)
    for match in _SHELL_RE.finditer(text):
        script = root / match["file"]
        if script.is_file():
            start = match.start("file")
            for need in _python_needs(blank(script.read_text(encoding="utf-8")), _directory(text, start, base)):
                yield replace(need, position=start)


def _is_venv(python: str) -> bool:
    return ".venv/" in python or python.endswith("venv-python")


def _place(step: dict[str, Any], inputs: dict[str, Any]) -> str:
    """The step's working directory; inside a local action it may be one of the action's inputs."""
    written = _WORKSPACE_RE.sub("$GITHUB_WORKSPACE", str(step.get("working-directory") or ""))
    return _at("", _INPUT_RE.sub(lambda match: str(inputs.get(match[1], match[0])), written))


def _bodies(steps: list[Any], root: Path, inputs: dict[str, Any] | None = None) -> Iterator[Body]:
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        identity = _workflow_shell_bodies._step_identity(step, index)
        condition = str(step.get("if") or "")
        if step.get("run") is not None:
            yield Body(identity, str(step["run"]), condition, _place(step, inputs or {}))
        action = _ACTION_RE.match(str(step.get("uses") or ""))
        manifest = root / action["action"] / "action.yml" if action else None
        if manifest is not None and manifest.is_file():
            local = yaml.safe_load(manifest.read_text(encoding="utf-8"))
            given = {name: (spec or {}).get("default", "") for name, spec in (local.get("inputs") or {}).items()}
            for inner in _bodies((local.get("runs") or {}).get("steps") or [], root, given | (step.get("with") or {})):
                both = " && ".join(filter(None, (condition, inner.condition)))
                yield replace(inner, step=f"{identity}/{inner.step}", condition=both)


def _clauses(condition: str) -> frozenset[str]:
    return frozenset(clause.strip() for clause in condition.split("&&") if clause.strip())


def _any_unread(text: str, root: Path, blank: Callable[[str], str]) -> bool:
    scripts = [root / match["file"] for match in _SHELL_RE.finditer(text)]
    return _unread(text) or any(_unread(blank(path.read_text(encoding="utf-8"))) for path in scripts if path.is_file())


def _job_gaps(steps: list[Any], root: Path, blank: Callable[[str], str]) -> Iterator[tuple[str, str]]:
    bodies = [replace(body, text=_WORKSPACE_RE.sub("$GITHUB_WORKSPACE", blank(body.text))) for body in _bodies(steps, root)]
    has_venv = any("-m venv .venv" in body.text or _CREATES_VENV_RE.search(body.text) for body in bodies)
    installs: list[tuple[bool, frozenset[str], str]] = []
    for body in bodies:
        clauses = _clauses(body.condition)
        here = [
            (
                match.start(),
                ".venv/" in match["pip"],
                _at(_directory(body.text, match.start(), body.place), match["tree"] or ""),
            )
            for match in _INSTALL_RE.finditer(body.text)
        ]
        here += [
            (
                match.start(),
                bool(match["venv"]),
                _at(_directory(body.text, match.start(), body.place), match["tree"] or ""),
            )
            for match in INSTALLED_RE.finditer(body.text)
            if (match["venv"] or ".venv").strip("\"'") == ".venv"
        ]
        for need in _needs(body.text, body.place, root, blank):
            venv = need.venv and has_venv
            earlier = [(under <= clauses, place) for kind, under, place in installs if kind == venv]
            earlier += [(True, place) for at, kind, place in here if at < need.position and kind == venv]
            installed = False
            for serves, place in earlier:
                # A later install from another checkout replaces the package.
                installed = place == need.place and (serves or installed)
            if not (need.on_path or installed or _finds_package_itself(need.module)) and uses_package(need.module):
                yield body.step, (_ELSEWHERE if need.place else _MISSING).format(module=need.module, place=need.place)
        if _any_unread(body.text, root, blank):
            yield body.step, _UNREADABLE
        installs.extend((kind, clauses, place) for _, kind, place in here)


def check_package_installs(blank: Callable[[str], str]) -> tuple[list[str], int]:
    """(violations, jobs examined) over the live workflows; `blank` removes shell comments, keeping offsets."""
    violations: list[str] = []
    examined = 0
    root = Path(_common.ROOT)
    for path in _workflow_shell_bodies._iter_workflows():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            violations.append(f"dependency-install guard: .github/workflows/{path.name} does not parse: {error}")
            continue
        jobs = data.get("jobs") if isinstance(data, dict) else None
        for job_id, job in (jobs or {}).items():
            steps = job.get("steps") if isinstance(job, dict) else None
            if not isinstance(steps, list):
                continue
            examined += 1
            for step, gap in dict.fromkeys(_job_gaps(steps, root, blank)):
                violations.append(f"dependency-install guard: .github/workflows/{path.name}::{job_id}::{step} {gap}")
    return violations, examined
