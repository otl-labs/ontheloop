"""No live module imports the retired executor package (rec-5866; rec-5868 deletes the package and this guard's lists).

The pre-merge half is .importlinter's live-code-never-imports-retired-executor contract over the known callers; this scan
is the full-tier half over every Python file under scripts/, src/ and tests/, including deferred imports and dotted
patch or import_module targets that import-linter cannot see. Relative imports resolve against the file's package.
Not scanned (residual): names built at runtime (f-strings, concatenation, import_module with a package argument), Python
outside scripts/, src/ and tests/, and non-Python carriers (registry commands, workflows), which rec-5866 repaired by hand.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_ROOTS = ("scripts", "src", "tests")
_RETIRED_DIRS = ("scripts/executor/", "tests/executor/", "tests/execute_recommendation/")
_RETIRED_FILES = frozenset({"scripts/execute_recommendation.py"})
_RETIRED_TEST_PREFIX = "tests/test_executor_"
# Live-tree files that still serve only the retired executor; rec-5868's deletion change removes each with its target.
_PENDING_DELETION = frozenset(
    {
        "tests/conftest.py",
        "tests/test_jsonl_store_decision.py",
        "tests/test_postflight_gates.py",
        "tests/test_step_runner.py",
        "tests/validate/test_gate_failure_summary.py",
    }
)
# rec-5867 drops this handler's unbundled import; the entry is inert once it has.
_PENDING_HANDLER = frozenset({"src/data/handlers/findings_processor_handler.py"})
_SELF = Path(__file__).resolve()
_TARGET = re.compile(r"^scripts\.(executor|execute_recommendation)(\.|:|$)")
_COMPOSITE = re.compile(r"(?:^|\s)-m\s+scripts\.(executor|execute_recommendation)(?:[.\s:]|$)")
_TARGET_LEAVES = frozenset({"executor", "execute_recommendation"})


def _is_retired(rel: str) -> bool:
    return (
        rel.startswith(_RETIRED_DIRS)
        or rel in _RETIRED_FILES
        or (rel.startswith(_RETIRED_TEST_PREFIX) and "/" not in rel[len("tests/") :])
    )


def _absolute_module(node: ast.ImportFrom, package: tuple[str, ...]) -> str | None:
    if node.level == 0:
        return node.module
    if node.level - 1 > len(package):
        return None
    base = list(package[: len(package) - (node.level - 1)])
    return ".".join(base + ([node.module] if node.module else []))


def offending_references(source: str, package: tuple[str, ...] = ()) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend(f"l.{node.lineno} import {a.name}" for a in node.names if _TARGET.match(a.name))
        elif isinstance(node, ast.ImportFrom) and (module := _absolute_module(node, package)):
            if _TARGET.match(module):
                found.append(f"l.{node.lineno} from {module}")
            elif module == "scripts":
                found.extend(f"l.{node.lineno} from scripts import {a.name}" for a in node.names if a.name in _TARGET_LEAVES)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and (_TARGET.match(node.value) or _COMPOSITE.search(node.value))
        ):
            found.append(f"l.{node.lineno} {node.value!r}")
    return found


def live_offenders(repo: Path) -> dict[str, list[str]]:
    offenders: dict[str, list[str]] = {}
    for root in _ROOTS:
        for path in sorted((repo / root).rglob("*.py")):
            rel = path.relative_to(repo).as_posix()
            if path.resolve() == _SELF:
                continue
            if "__pycache__" in rel or _is_retired(rel) or rel in _PENDING_DELETION or rel in _PENDING_HANDLER:
                continue
            hits = offending_references(path.read_text(encoding="utf-8"), tuple(rel.split("/")[:-1]))
            if hits:
                offenders[rel] = hits
    return offenders


def test_no_live_module_imports_scripts_executor() -> None:
    assert live_offenders(_REPO) == {}, "import the live homes (src.schemas.rec, src.schemas.decision, scripts.ops_portal.*)"


def test_every_reference_form_is_caught(tmp_path: Path) -> None:
    forms = {
        "scripts/a.py": "import scripts.executor.jsonl_store\n",
        "scripts/b.py": "def f():\n    from scripts.executor.acceptance_lint import lint_acceptance_command\n",
        "scripts/c.py": "from scripts import executor\n",
        "src/d.py": "from scripts.execute_recommendation import main\n",
        "tests/test_e.py": "from unittest.mock import patch\n\n@patch('scripts.executor.jsonl_store.X')\ndef t(m): ...\n",
        "tests/test_f.py": "import importlib\nimportlib.import_module('scripts.executor')\n",
        "scripts/h.py": "from .executor import jsonl_store\n",
        "scripts/sub/i.py": "from ..executor.plan import save_plan\n",
        "scripts/j.py": "from . import execute_recommendation\n",
        "scripts/m.py": "ENTRY = 'scripts.executor:main'\n",
        "scripts/n.py": "CMD = 'bin/venv-python -m scripts.execute_recommendation --dry-run'\n",
    }
    allowed = {
        "scripts/executor/x.py": "from scripts.executor.plan import save_plan\n",
        "tests/test_executor_x.py": "import scripts.executor.plan\n",
        "tests/test_g.py": "PATH = 'scripts/executor/plan.py'\nNAME = 'scripts.executors_other'\n",
        "tests/conftest.py": "import scripts.executor.plan\n",
        "src/k.py": "from .executor import x\n",
        "scripts/sub/l.py": "from .executor import x\n",
    }
    for rel, text in {**forms, **allowed}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    assert sorted(live_offenders(tmp_path)) == sorted(forms)
