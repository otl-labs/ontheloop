"""First-party package guard (Decision 292 cl.2, cl.3 and cl.6; rec-5790).

Holds four rules over tracked and untracked-not-ignored files: no repository-root import name beyond the
import-linter root packages and the pytest test roots, the build root packages/ontheloop-py/src holding only the
regular ontheloop package, no Python under the root ontheloop/ instance folder, and no second ontheloop package.
Never raises. The wheel-contents leg is rec-5593's and the import-graph legs are rec-5571's and rec-5814's. A nested
git repository that is untracked is listed as name/ and treated as a link; it is named by git once staged as a gitlink.
"""

from __future__ import annotations

import ast
import configparser
import os
import re
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

from scripts.checks import _common, registry
from scripts.checks._source_roots import DECLARATION, SourceRoot, declared_source_roots
from scripts.checks._testpaths import declared_test_roots

IMPORTABLE = (".py", ".pyi", ".pyw", ".pyc", ".so", ".pyd")
INSTANCE_BANNED = IMPORTABLE + (".pyx", ".pxd", ".pth")
BUILD_ROOT = "packages/ontheloop-py/src"
PACKAGE = "ontheloop"
PARTIAL_LIST_EXEMPT = {
    "scripts/checks/deps/fast_tier_harness.py": "the pinned historical corpus names the trees its cases were chosen from",
    "scripts/ci_rca/coverage.py": "rec-6825",
    "scripts/ci_rca/fingerprint.py": "rec-6825",
    "scripts/checks/decisions/consolidation_inventory/_citations.py": "rec-6825",
    "scripts/checks/decisions/consolidation_inventory/_structured.py": "rec-6825",
    "scripts/checks/hygiene/derived_list_scan.py": "rec-6825",
    "scripts/recs_related/mentions.py": "rec-6825",
    "scripts/recs_related/neighbourhood.py": "rec-6825",
    "scripts/roadmap/plan_lint/companions.py": "rec-6825",
    "scripts/checks/_scaffolding.py": "rec-6827",
    "scripts/checks/ci_guards/validate_persona_github_agnosticism.py": "rec-6827",
    "scripts/checks/ci_guards/validate_trusted_plan_environment.py": "rec-6827",
    "scripts/checks/ci_guards/validate_workflow_dependency_install.py": "rec-6827",
    "scripts/checks/hygiene/validate_status_line_emitters.py": "rec-6827",
    "scripts/checks/hygiene/validate_vacuity_justified.py": "rec-6827",
    "scripts/checks/misc/validate_capture_coverage.py": "rec-6827",
    "scripts/checks/ops_governance/validate_recs_read_topology.py": "rec-6827",
    "scripts/checks/verification/validate_weakening_candidates.py": "rec-6827",
    "scripts/dead_code_detector.py": "rec-6827",
    "scripts/roadmap/plan_scope_entry.py": "rec-6825",
    "scripts/personas/reference_hits.py": "rec-6820",
    "scripts/personas/review_context.py": "rec-6820",
}


def _tail(path: str, base: str) -> list[str] | None:
    if not base:
        return path.split("/")
    prefix = base + "/"
    return path[len(prefix) :].split("/") if path.startswith(prefix) else None


def top_level_names(paths: Iterable[str], base: str, links: Iterable[str] = ()) -> dict[str, str]:
    names: dict[str, str] = {}
    for path in paths:
        parts = _tail(path, base)
        if not parts:
            continue
        suffix = PurePosixPath(parts[-1]).suffix
        if len(parts) == 1:
            if suffix in IMPORTABLE or suffix == ".pth":
                names.setdefault(parts[0].split(".")[0], path)
        elif suffix in IMPORTABLE and all(p.isidentifier() for p in parts[:-1]):
            names.setdefault(parts[0], path)
    for path in links:
        parts = _tail(path.rstrip("/"), base)
        if not parts or not all(p.isidentifier() for p in parts[:-1]):
            continue
        last = parts[-1]
        if last.isidentifier() or PurePosixPath(last).suffix in IMPORTABLE:
            names.setdefault(last.split(".")[0] if len(parts) == 1 else parts[0], path)
    return names


def _git_paths() -> tuple[list[str], list[str], str | None]:
    kw = {"capture_output": True, "text": True, "encoding": "utf-8", "cwd": _common.ROOT}
    listed = _common.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], **kw)
    staged = _common.run(["git", "ls-files", "-z", "-s"], **kw)
    if listed.returncode != 0 or staged.returncode != 0:
        return [], [], "git ls-files exited non-zero"
    paths = [p for p in listed.stdout.split("\0") if p]
    links = [e.split("\t", 1)[1] for e in staged.stdout.split("\0") if e[:6] in ("120000", "160000") and "\t" in e]
    links += [p for p in paths if p.endswith("/") or (p not in links and os.path.islink(_common.ROOT / p))]
    return paths, links, None


def _linter_root_names(root: Path) -> set[str]:
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string((root / ".importlinter").read_text(encoding="utf-8"))
    return set(cfg.get("importlinter", "root_packages").split())


def _source_root_findings(base: Path, paths: list[str]) -> list[tuple[str, list[str], str]]:
    sources = declared_source_roots(base)
    if sources.state != "declared":
        return [("source roots", [sources.reason], "declare them")]
    return [
        (
            "source roots and import-linter root packages differ",
            sorted({r.name for r in sources.roots} ^ _linter_root_names(base)),
            f"declare each root in both {DECLARATION} and .importlinter root_packages",
        ),
        (
            "source root is not a regular package",
            [
                f"{r.directory}/__init__.py (missing)"
                for r in sources.roots
                if not (base / r.directory / "__init__.py").is_file()
            ],
            "every check would scan it as empty",
        ),
        (
            "own list of source roots that leaves one out",
            partial_root_lists(base, paths, sources.roots),
            "read scripts.checks._source_roots instead",
        ),
    ]


def _default_root_names(root: Path, failed: list[str]) -> set[str] | None:
    try:
        names = _linter_root_names(root)
    except (OSError, ValueError, KeyError, TypeError, configparser.Error) as exc:
        failed.append(f"first-party packages: cannot read .importlinter or pyproject.toml root names: {exc!r}")
        return None
    declared = declared_test_roots(root)
    if declared.state != "declared":
        failed.append(f"first-party packages: cannot read .importlinter or pyproject.toml root names: {declared.reason}")
        return None
    return names | {r.split("/")[0] for r in declared.roots}


def _probe_instance_root(root: Path) -> list[str]:
    hits: list[str] = []
    folder = root / PACKAGE
    if folder.is_dir():
        try:
            for entry in os.scandir(folder):
                if entry.is_file() and (Path(entry.name).suffix in INSTANCE_BANNED or entry.name == "py.typed"):
                    hits.append(f"{PACKAGE}/{entry.name}")
        except OSError as exc:
            hits.append(f"{PACKAGE}/ (unreadable: {exc!r})")
    hits += [f"{PACKAGE}{s}" for s in INSTANCE_BANNED if (root / f"{PACKAGE}{s}").exists()]
    return hits


def _second_package(paths: Iterable[str]) -> list[str]:
    own = (f"{BUILD_ROOT}/{PACKAGE}/", f"{PACKAGE}/")
    hits = []
    for path in paths:
        parts = path.split("/")
        if path.startswith(own):
            continue
        holds = len(parts) > 1 and parts[-2] == PACKAGE and PurePosixPath(parts[-1]).suffix in IMPORTABLE
        named = parts[-1].split(".")[0] == PACKAGE and PurePosixPath(parts[-1]).suffix in IMPORTABLE
        if holds or named:
            hits.append(path)
    return hits


def partial_root_lists(root: Path, paths: Iterable[str], roots: Sequence[SourceRoot]) -> list[str]:
    """Python files whose own collection or regex names two source roots and leaves another one out."""
    top = [r.directory for r in roots if "/" not in r.directory]
    nested = [r.directory for r in roots if "/" in r.directory]
    pair = re.compile("|".join(rf"\b{a}\|{b}\b" for a in top for b in top if a != b))
    hits = []
    for path in paths:
        if not path.endswith(".py") or path in PARTIAL_LIST_EXEMPT or path.startswith("tests/"):
            continue
        try:
            text = (root / path).read_text(encoding="utf-8")
            if sum(name in text for name in top) < 2:
                continue
            tree = ast.parse(text)
        except (OSError, ValueError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                held = [e.value.rstrip("/") for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                partial = sum(name in held for name in top) > 1 and not all(
                    any(f"{directory}/".startswith(f"{h}/") for h in held) for directory in nested
                )
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and pair.search(node.value):
                partial = not all(f"|{directory.split('/')[0]}" in node.value for directory in nested)
            else:
                continue
            if partial:
                hits.append(f"{path}:{node.lineno}")
    return hits


@registry.register("validate_first_party_packages")
def validate_first_party_packages(
    failed: list[str],
    paths: list[str] | None = None,
    links: list[str] | None = None,
    root_names: set[str] | None = None,
    root: Path | None = None,
) -> None:
    base = root or _common.ROOT
    if paths is None:
        paths, git_links, error = _git_paths()
        if error:
            failed.append(f"first-party packages: {error}")
            return
        links = git_links if links is None else links
    links = links or []
    live = root_names is None
    if root_names is None:
        root_names = _default_root_names(base, failed)
        if root_names is None:
            return
    registry.examined(len(paths), unit="paths")
    bad: list[str] = []

    def _leg(label: str, hits: Iterable[str], fix: str) -> None:
        listed = sorted(set(hits))
        if listed:
            bad.extend(listed)
            failed.append(f"first-party packages: {label}: {', '.join(listed)} -- {fix}")

    for finding in _source_root_findings(base, paths) if live else ():
        _leg(*finding)
    root_hits = top_level_names(paths, "", links)
    _leg(
        "unlisted top-level import name",
        (p for n, p in root_hits.items() if n not in root_names - {PACKAGE}),
        "move the code under scripts/ or src/, or declare it in .importlinter root_packages first (Decision 292 cl.2)",
    )
    build_hits = top_level_names(paths, BUILD_ROOT, links)
    _leg(
        f"second name in {BUILD_ROOT}",
        (p for n, p in build_hits.items() if n != PACKAGE),
        f"{BUILD_ROOT} holds only the {PACKAGE} package (cl.2)",
    )
    if f"{BUILD_ROOT}/{PACKAGE}/__init__.py" not in paths:
        _leg(
            "build package is not regular",
            [f"{BUILD_ROOT}/{PACKAGE}/__init__.py (missing)"],
            "the build package must be a regular package so it wins over the instance root (cl.2)",
        )
    banned = (
        p
        for p in paths
        if p.startswith(f"{PACKAGE}/") and (PurePosixPath(p).suffix in INSTANCE_BANNED or p.endswith("/py.typed"))
    )
    _leg(
        "Python under the instance root",
        [*banned, *_probe_instance_root(base)],
        f"the root {PACKAGE}/ folder holds no Python (cl.6)",
    )
    _leg("second ontheloop package", _second_package(paths), "one ontheloop package only (cl.3)")
    if bad:
        registry.failure_detail(sorted(set(bad)))
