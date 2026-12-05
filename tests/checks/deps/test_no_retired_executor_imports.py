"""The retired executor stays deleted (rec-5866 forbade live imports; rec-5868 deleted the package).

Three guards: the deleted paths stay absent; no Python module under scripts/, src/ or tests/ imports or patches the
retired modules (AST scan, including deferred imports and dotted patch or import_module targets); and no live
non-Python carrier (config, contracts, skills, workflows) names a deleted path. History (plans, audits, archived
Decisions, roadmap, session logs) is excluded by directory class in _HISTORY; each remaining named exemption carries
its reason and must still match, so a fixed carrier forces its exemption out.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[3]
_ROOTS = ("scripts", "src", "tests")
_DELETED_PATHS = (
    "scripts/executor",
    "scripts/execute_recommendation.py",
    "tests/executor",
    "tests/execute_recommendation",
    "config/agent/executor/prompts",
    "config/agent/executor/instructions",
)
_SELF = Path(__file__).resolve()
_TARGET = re.compile(r"^scripts\.(executor|execute_recommendation)(\.|:|$)")
_COMPOSITE = re.compile(r"(?:^|\s)-m\s+scripts\.(executor|execute_recommendation)(?:[.\s:]|$)")
_TARGET_LEAVES = frozenset({"executor", "execute_recommendation"})
_TEXT_PATTERN = (
    r"scripts/executor\b|scripts\.executor\b|execute_recommendation|config/agent/executor/(prompts|instructions)"
    r"|tests/executor\b|tests/execute_recommendation|test_executor_"
)
# History by directory class: records of what happened, never rewritten (plans, audits, Decisions, roadmap, logs), the
# generated cost table, and test code (its fixture strings name paths as data; the AST scan above covers its imports).
_HISTORY = (
    "docs/plans/",
    "docs/audit-prompts/",
    "audits/",
    "docs/DECISIONS.md",
    "docs/DECISIONS_ARCHIVE.md",
    "docs/decisions-index.json",
    "docs/SESSION_LOG_ARCHIVE.md",
    "docs/ROADMAP-PLATFORM.yaml",
    "docs/ROADMAP-PLATFORM-ARCHIVE.yaml",
    "config/agent/fast_tier/module_costs.json",
    "tests/fixtures/",
)
# path -> reason. Each must still match the pattern, or the test fails so the exemption leaves with the fix.
_EXEMPT: dict[str, str] = {
    "config/agent/verification_registry/entries/rec-3219-life1-tree-paths-rehomed.yaml": "evidence asserts roadmap text",
    "config/agent/verification_registry/entries/roadmap-exr050809-concept-coverage.yaml": "evidence asserts roadmap text",
    "config/agent/verification_registry/entries/t414-offline-persona-eval-lane.yaml": "evidence asserts roadmap text",
    "scripts/test_coverage_checker.py": "the fixed rec-2709 roster of 23 historical test homes",
}
# tier item id -> reason. Each listed entry must still match the pattern, so a fixed item forces its exemption out.
_ROADMAP_EXEMPT: dict[str, str] = {
    "T1.5": "rec-5916 re-grounds its deleted-path scope entries",
    "T2.29": "rec-5916 re-grounds its deleted-path scope entries",
    "T2.30": "rec-5916 re-grounds its deleted-path scope entries",
    "T4.21": "a planned new test_executor_boundary_guard.py, not a deleted path",
}
_DEAD_STATUSES = frozenset({"complete", "reserved"})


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
            if path.resolve() == _SELF or "__pycache__" in rel:
                continue
            hits = offending_references(path.read_text(encoding="utf-8"), tuple(rel.split("/")[:-1]))
            if hits:
                offenders[rel] = hits
    return offenders


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )


def tracked(repo: Path, *pathspecs: str) -> list[str]:
    done = _git(repo, "ls-files", "--", *pathspecs)
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def text_carriers(repo: Path) -> set[str]:
    done = _git(repo, "grep", "-lE", _TEXT_PATTERN, "--", ".")
    assert done.returncode in (0, 1), done.stderr
    out = done.stdout
    return {
        p for p in out.splitlines() if p and not p.startswith(_HISTORY) and not (p.startswith("tests/") and p.endswith(".py"))
    }


def test_retired_executor_paths_absent() -> None:
    # Tracked files decide absence: an ignored __pycache__ left in an old checkout is not the package coming back.
    assert tracked(_REPO, *_DELETED_PATHS, "tests/test_executor_*.py") == []


def test_text_pattern_catches_every_path_form() -> None:
    for form in ("see scripts/executor.", "`tests/executor`", "scripts/executor/plan.py", "scripts.executor.plan"):
        assert re.search(_TEXT_PATTERN, form), form
    for form in ("scripts/executor_tools.py", "config/agent/executor/capabilities.yaml"):
        assert not re.search(_TEXT_PATTERN, form), form


def test_no_live_module_imports_scripts_executor() -> None:
    assert live_offenders(_REPO) == {}, (
        "the retired executor is deleted; import its live homes (src.schemas, scripts.ops_portal)"
    )


def test_no_live_carrier_names_a_deleted_path() -> None:
    carriers = text_carriers(_REPO)
    assert carriers - set(_EXEMPT) == set()
    assert set(_EXEMPT) - carriers == set(), "an exempted carrier no longer names a deleted path: drop its exemption"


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
        "tests/conftest.py": "import scripts.executor.plan\n",
    }
    allowed = {
        "tests/test_g.py": "PATH = 'scripts/executor/plan.py'\nNAME = 'scripts.executors_other'\n",
        "src/k.py": "from .executor import x\n",
        "scripts/sub/l.py": "from .executor import x\n",
    }
    for rel, text in {**forms, **allowed}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    assert sorted(live_offenders(tmp_path)) == sorted(forms)


def _live_scope_hits(roadmap: Path) -> dict[str, list[str]]:
    items = yaml.safe_load(roadmap.read_text(encoding="utf-8"))["tier_items"]
    hits: dict[str, list[str]] = {}
    for item in items:
        if item.get("status") in _DEAD_STATUSES:
            continue
        matched = [str(e) for e in (item.get("files_in_scope") or []) if re.search(_TEXT_PATTERN, str(e))]
        if matched:
            hits[str(item["id"])] = matched
    return hits


def test_no_live_tier_item_scopes_a_deleted_path() -> None:
    hits = _live_scope_hits(_REPO / "docs" / "ROADMAP-PLATFORM.yaml")
    assert set(hits) - set(_ROADMAP_EXEMPT) == set(), "a live tier item scopes a deleted executor path: re-point it"
    assert set(_ROADMAP_EXEMPT) - set(hits) == set(), (
        "an exempted tier item no longer scopes a deleted path: drop its exemption"
    )


def test_live_scope_reader_handles_missing_null_and_unknown_status(tmp_path: Path) -> None:
    roadmap = tmp_path / "r.yaml"
    roadmap.write_text(
        "tier_items:\n"
        "  - {id: A, status: complete, files_in_scope: [scripts/executor/x.py]}\n"
        "  - {id: B, status: reserved, files_in_scope: [scripts/executor/x.py]}\n"
        "  - {id: C, status: weird, files_in_scope: [scripts/executor/x.py]}\n"
        "  - {id: D, status: open, files_in_scope: null}\n"
        "  - {id: E, status: open}\n"
        "  - {id: F, status: open, files_in_scope: [config/agent/executor/capabilities.yaml]}\n",
        encoding="utf-8",
    )
    assert _live_scope_hits(roadmap) == {"C": ["scripts/executor/x.py"]}
