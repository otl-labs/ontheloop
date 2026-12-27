"""scripts.checks._common.ROOT rides the scripts.paths resolver (rec-5564): switch, lazy reads, precedence, import safety."""

from __future__ import annotations

import ast
import importlib
import os
import re
import subprocess
import symtable
import sys
from pathlib import Path
from unittest import mock

import pytest

from scripts import ops_data_portal
from scripts.checks import _common
from scripts.checks._source_roots import import_env, path_to_module, python_files, require_source_roots
from scripts.paths import ENV_VAR, use_project
from tests.fixtures.project_root import make_fixture_project

_COMMON_NAME = "scripts.checks._common"
_PKG = "scripts.checks"

REPO = Path(__file__).resolve().parents[3]
TREES = ("scripts", "src", ".claude/hooks", "packages/ontheloop-py/src")


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != ENV_VAR}
    env["PYTHONPATH"] = str(REPO)
    env.update(extra)
    return env


def _python(code: str, cwd: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=_env(**extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _importers() -> list[str]:
    found: list[str] = []
    for tree in ("scripts", "src"):
        for path in (REPO / tree).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if _COMMON_NAME not in text and f"from {_PKG} import" not in text:
                continue
            try:
                module = ast.parse(text)
            except SyntaxError:
                continue
            if any(_imports_common(node) for node in ast.walk(module)):
                parts = list(path.relative_to(REPO).with_suffix("").parts)
                if parts[-1] == "__init__":
                    parts.pop()
                found.append(".".join(parts))
    return sorted(found)


def _imports_common(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        if node.module == _PKG:
            return any(alias.name == "_common" for alias in node.names)
        return node.module == _COMMON_NAME
    if isinstance(node, ast.Import):
        return any(alias.name == _COMMON_NAME for alias in node.names)
    return False


def test_migrated_check_runs_against_fixture_project_from_other_cwd(tmp_path: Path) -> None:
    project = make_fixture_project(tmp_path)
    sub = project / "deep" / "er"
    sub.mkdir(parents=True)
    done = _python(
        "import scripts.checks.hygiene.validate_placement; from scripts.checks import _common; print(_common.ROOT)", sub
    )
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()).resolve() == project.resolve()


def test_root_follows_use_project(tmp_path: Path) -> None:
    project = make_fixture_project(tmp_path)
    before = _common.ROOT
    with use_project(project):
        assert _common.ROOT == project
    assert _common.ROOT == before


def test_root_patch_still_steers_internal_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with mock.patch(f"{_COMMON_NAME}.ROOT", tmp_path):
        assert _common._root() == tmp_path
    with mock.patch.object(_common, "ROOT", tmp_path):
        assert _common._root() == tmp_path
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    assert _common._root() == tmp_path
    monkeypatch.undo()
    assert _common._root() != tmp_path


def test_root_patch_wins_over_use_project(tmp_path: Path) -> None:
    project = make_fixture_project(tmp_path / "p")
    patched = tmp_path / "patched"
    with use_project(project), mock.patch(f"{_COMMON_NAME}.ROOT", patched):
        assert _common.ROOT == patched
        assert _common._root() == patched


def test_import_outside_project_does_not_raise(tmp_path: Path) -> None:
    modules = _importers()
    assert any(m.endswith("plan_obligations") for m in modules) and any(m.endswith(".validate") for m in modules)
    code = (
        "import importlib\nbad = []\nfor name in %r:\n    try:\n        importlib.import_module(name)\n"
        "    except BaseException as exc:\n        bad.append((name, type(exc).__name__, str(exc)[:120]))\n"
        "print(bad)\nraise SystemExit(1 if any(b[1] == 'ProjectRootNotFound' for b in bad) else 0)\n" % (modules,)
    )
    done = _python(code, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr


def test_plan_obligations_report_from_outside_project(tmp_path: Path) -> None:
    plan = REPO / "docs" / "plans" / "PLAN-common-root-onto-resolver.yaml"
    code = (
        "from pathlib import Path\nfrom scripts.roadmap import plan_obligations as p\n"
        f"print(p.build_report(Path({str(plan)!r})))\n"
    )
    done = _python(code, tmp_path, **{ENV_VAR: str(REPO)})
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip()


class _ReadFinder(ast.NodeVisitor):
    """Collects import-time reads of ROOT through a receiver bound to scripts.checks._common."""

    def __init__(self, receivers: set[str]) -> None:
        self.receivers = receivers
        self.hits: list[int] = []

    def _is_read(self, node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "ROOT"
            and isinstance(node.value, ast.Name)
            and node.value.id in self.receivers
        )

    def generic_visit(self, node: ast.AST) -> None:
        if self._is_read(node):
            self.hits.append(getattr(node, "lineno", 0))
        super().generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        for expr in (*node.decorator_list, *node.args.defaults, *(d for d in node.args.kw_defaults if d)):
            self.visit(expr)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Lambda(self, node: ast.Lambda) -> None:
        return None


def _import_time_reads(text: str) -> list[int]:
    tree = ast.parse(text)
    receivers: set[str] = set()
    hits: list[int] = []
    for node in tree.body:
        for sub in ast.walk(node):
            if isinstance(sub, ast.ImportFrom) and sub.module == _PKG:
                receivers.update(a.asname or a.name for a in sub.names if a.name == "_common")
            elif isinstance(sub, ast.Import):
                receivers.update(a.asname for a in sub.names if a.name == _COMMON_NAME and a.asname)
            elif isinstance(sub, ast.ImportFrom) and sub.module == _COMMON_NAME:
                if any(a.name == "ROOT" for a in sub.names) and node in tree.body:
                    hits.append(sub.lineno)
    finder = _ReadFinder(receivers)
    for node in tree.body:
        finder.visit(node)
    return sorted(hits + finder.hits)


def test_no_import_time_root_reads() -> None:
    offenders: dict[str, list[int]] = {}
    for tree in TREES:
        for path in (REPO / tree).rglob("*.py"):
            try:
                lines = _import_time_reads(path.read_text(encoding="utf-8"))
            except (SyntaxError, ValueError):
                continue
            if lines:
                offenders[path.relative_to(REPO).as_posix()] = lines
    assert offenders == {}


def test_import_time_read_finder_flags_each_form() -> None:
    head = "from scripts.checks import _common\n"
    assert _import_time_reads(head + "X = _common.ROOT / 'a'\n") == [2]
    assert _import_time_reads(head + "def f(a=_common.ROOT):\n    pass\n") == [2]
    assert _import_time_reads(head + "class C:\n    r = _common.ROOT\n") == [3]
    assert _import_time_reads("from scripts.checks._common import ROOT\n") == [1]
    assert _import_time_reads(head + "def f():\n    return _common.ROOT\n") == []
    assert _import_time_reads("from scripts.preflight import _common\nX = _common.ROOT\n") == []


# Modules whose module-level __getattr__ mypy still sees, with the rec that hides it. Entries only leave.
_SEEN_BY_MYPY = {"src.common.ducklake_runtime": "rec-7357"}


def _binds_lazy_hook(text: str) -> bool:
    """Whether the module binds __getattr__ at its top level, in any block and by any statement."""
    # Not seen: __getattr__ set through globals(), setattr or a function's global statement.
    names = symtable.symtable(text, "module", "exec")
    return "__getattr__" in names.get_identifiers() and names.lookup("__getattr__").is_local()


def _lazy_modules() -> dict[str, Path]:
    """Dotted name and file of each module under the declared source roots that binds a module-level __getattr__."""
    roots = require_source_roots(REPO)
    found: dict[str, Path] = {}
    for path in python_files(REPO):
        text = path.read_text(encoding="utf-8")
        if "__getattr__" in text and _binds_lazy_hook(text):
            found[str(path_to_module(path.relative_to(REPO).as_posix(), roots))] = path
    return found


def _declared(path: Path) -> set[str]:
    """The names a lazy module declares for mypy: bare annotations no function fills later, and the portal's functions."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    filled = {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}
    names = {ast.unparse(node.target) for node in tree.body if isinstance(node, ast.AnnAssign) and node.value is None}
    return (names - filled) | (ops_data_portal._LAZY_DECISIONS_NAMES if path == Path(ops_data_portal.__file__) else set())


def _mypy_errors(modules: dict[str, Path], reads: list[tuple[str, str]], tmp_path: Path) -> list[tuple[str, str]]:
    """The (module, attribute) reads mypy refuses, with every module outside `modules` skipped to stay within seconds."""
    probe = tmp_path / "probe.py"
    alias = {name: f"m{number}" for number, name in enumerate(modules)}
    lines = [*(f"import {name} as {short}" for name, short in alias.items()), *(f"{alias[m]}.{a}" for m, a in reads)]
    probe.write_text("\n".join(lines) + "\n", encoding="utf-8")
    command = [sys.executable, "-m", "mypy", "--follow-imports=skip", f"--cache-dir={os.devnull}", *map(str, modules.values())]
    done = subprocess.run(
        [*command, str(probe)],
        cwd=REPO,
        env=import_env(REPO, require_source_roots(REPO), "MYPYPATH"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert re.search(r"^(Found \d+ error|Success: )", done.stdout, re.MULTILINE), done.stdout + done.stderr
    refused = re.findall(rf"^{re.escape(str(probe))}:(\d+): error: .*\[attr-defined\]$", done.stdout, re.MULTILINE)
    assert len(refused) == done.stdout.count(": error: "), done.stdout
    return [reads[int(line) - 1 - len(modules)] for line in refused]


def test_lazy_attributes_are_typed(tmp_path: Path) -> None:
    modules = _lazy_modules()
    assert _COMMON_NAME in modules and set(_SEEN_BY_MYPY) <= set(modules)
    typed = sorted(set(modules) - set(_SEEN_BY_MYPY))
    unknown = [(module, "no_such_attribute") for module in sorted(modules)]
    served = [(module, name) for module in typed for name in sorted(_declared(modules[module]))]
    assert {module for module, _ in served} == set(typed)
    refused = _mypy_errors(modules, unknown + served, tmp_path)
    assert refused == [(module, "no_such_attribute") for module in typed]


def test_declared_lazy_attributes_are_served() -> None:
    for name, path in _lazy_modules().items():
        module = importlib.import_module(name)
        assert [attribute for attribute in _declared(path) if getattr(module, attribute, None) is None] == [], name
        with pytest.raises(AttributeError, match="no_such_attribute"):
            module.no_such_attribute


def test_lazy_hook_finder_sees_each_form() -> None:
    seen = _binds_lazy_hook
    assert seen("def __getattr__(name): ...\n") and seen("__getattr__ = f\n")
    assert seen("if x:\n    pass\nelse:\n    __getattr__ = f\n")
    assert seen("__getattr__: Hook = f\n") and seen("from m import hook as __getattr__\n")
    assert not seen("class C:\n    def __getattr__(self, name): ...\n") and not seen("x = '__getattr__'\n")


_BLOCKS = {
    "try": "try:\n    {}\nfinally:\n    pass\n",
    "except": "try:\n    pass\nexcept E:\n    {}\n",
    "finally": "try:\n    pass\nfinally:\n    {}\n",
    "with": "with x:\n    {}\n",
    "for": "for y in x:\n    {}\n",
    "while": "while x:\n    {}\n",
    "match": "match x:\n  case 1:\n    {}\n",
}


@pytest.mark.parametrize("block", _BLOCKS.values(), ids=_BLOCKS)
def test_lazy_hook_finder_sees_try_and_with_blocks(block: str) -> None:
    assert _binds_lazy_hook(block.format("def __getattr__(name): ..."))
    assert not _binds_lazy_hook(block.format("def other(__getattr__): ..."))


def test_name_a_function_fills_is_not_a_declared_lazy_name(tmp_path: Path) -> None:
    module = tmp_path / "module.py"
    module.write_text("LAZY: int\nCACHE: int\ndef fill():\n    global CACHE\n    CACHE = LAZY = 1\n", encoding="utf-8")
    assert _declared(module) == {"LAZY"}
