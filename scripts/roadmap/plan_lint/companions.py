"""Gating derivations (pre_glob_closure, accounting_baseline_strike, class_d_amendment_entry,
registry_shard_disposition, premerge_walk_shard, coverage_home_missing, coverage_home_unscoped) plus the advisory
frozen_companions row. Each takes plan_lint's Ctx and returns lines."""

from __future__ import annotations

import ast
import fnmatch
import json
import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import yaml

from scripts.checks._source_roots import SourceRoot, module_stem, path_to_module, require_source_roots
from scripts.paths import CONTRACTS_REL, role_rel

if TYPE_CHECKING:
    from scripts.roadmap.plan_lint import Ctx


def _yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None


def _module_of(rel: str, roots: tuple[SourceRoot, ...]) -> str:
    """The import name of a .py path; a path outside the source roots (tests, hooks) keeps its own segments."""
    return path_to_module(rel, roots) or rel[:-3].removesuffix("/__init__").replace("/", ".")


def _py_rows(ctx: Ctx) -> list[dict[str, Any]]:
    return [r for r in ctx.scope if r["file"].endswith(".py") and r["action"] in ("Create", "Modify")]


def _undeclared_reach(ctx: Ctx, rows: list[dict[str, Any]]) -> list[str]:
    from scripts.checks.deps import validate_pre_glob_closure as closure  # noqa: PLC0415

    view = closure._reachable_view(ctx.root)
    roots = require_source_roots(ctx.root)
    reach = {e.name: closure._closure_modules(view, e.module) for e in closure._gated_entries()}
    lines = []
    for row in rows:
        names = sorted(n for n, mods in reach.items() if _module_of(row["file"], roots) in mods)
        if names:
            lines.append(f"{row['file']} is reached by gated --pre Entries ({', '.join(names)}); declare new_imports")
    return lines


def pre_glob_closure(ctx: Ctx) -> list[str]:
    rows = _py_rows(ctx)
    if not rows:
        return []
    roots = require_source_roots(ctx.root)
    edges, declared = [], False
    for row in rows:
        for target in row.get("new_imports") or []:
            declared = True
            edges.append((_module_of(row["file"], roots), target))
    if ctx.report:
        ctx.extra_advisory.extend(_undeclared_reach(ctx, [r for r in rows if not r.get("new_imports")]))
    if not declared:
        return []
    from scripts.checks.deps import validate_pre_glob_closure as closure  # noqa: PLC0415

    creates = {_module_of(r["file"], roots): r["file"] for r in rows if r["action"] == "Create"}
    uncovered = closure.uncovered_after_edges(edges, creates, ctx.root)
    files = {r["file"] for r in ctx.scope}
    lines = []
    for name, paths in sorted(uncovered.items()):
        entry = closure.registry._ALL_ENTRIES[name]
        manifest = f"{module_stem(entry.module.rsplit('.', 1)[0], roots)}/_manifest.py"
        if manifest not in files:
            lines.append(
                f"declared new_imports leave {', '.join(paths)} outside the pre_globs of Entry {name}; "
                f"{manifest} is required in scope"
            )
    return lines


def accounting_baseline_strike(ctx: Ctx) -> list[str]:
    from scripts.checks import registry  # noqa: PLC0415

    baseline = role_rel("check_accounting_baseline")
    data = _yaml(ctx.root / baseline)
    names = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(names, list) or any(r["file"] == baseline for r in ctx.scope):
        return []
    modules = {}
    roots = require_source_roots(ctx.root)
    for name in names:
        entry = registry._ALL_ENTRIES.get(name)
        if entry is not None:
            modules[module_stem(entry.module, roots) + ".py"] = name
    return [
        f"{r['file']} is the module of baselined check {modules[r['file']]}; {baseline} is required in scope "
        "(Decision 170 touch-it-fix-it)"
        for r in ctx.scope
        if r["action"] == "Modify" and r["file"] in modules
    ]


def class_d_amendment_entry(ctx: Ctx) -> list[str]:
    from scripts.checks.contracts import _population  # noqa: PLC0415

    lines = []
    for row in ctx.scope:
        file = row["file"]
        if row["action"] != "Modify" or not fnmatch.fnmatchcase(file, f"{CONTRACTS_REL}/*.yaml"):
            continue
        if _population.classify_file(_yaml(ctx.root / file)) == "class_d" and "amendment_log" not in str(
            row.get("purpose", "")
        ):
            lines.append(f"{file} is a Class D contract; its row's purpose must name a new amendment_log entry")
    return lines


def registry_shard_disposition(ctx: Ctx) -> list[str]:
    tests = {r["file"] for r in ctx.scope if r["action"] in ("Modify", "Delete") and r["file"].startswith("tests/")}
    tests = {t for t in tests if t.endswith(".py")}
    if not tests:
        return []
    plan_text = json.dumps(ctx.plan, default=str)
    in_scope = {r["file"] for r in ctx.scope}
    lines = []
    for shard in sorted((ctx.root / role_rel("verification_registry") / "entries").glob("*.yaml")):
        data = _yaml(shard)
        spec = data.get("check_spec") if isinstance(data, dict) else None
        if not isinstance(spec, dict):
            continue
        text = f"{spec.get('node_id', '')} {spec.get('command', '')}"
        hit = sorted(t for t in tests if t in text)
        check_id = str(data.get("check_id", shard.stem))
        rel = f"{role_rel('verification_registry')}entries/{shard.name}"
        if hit and rel not in in_scope and check_id not in plan_text:
            lines.append(f"graduated shard {check_id} names {hit[0]}; put {rel} in scope or name {check_id} as kept")
    return lines


def _step_texts(step: dict[str, Any]) -> list[str]:
    literals = step.get("expected_literals")
    texts = [step["command"]] if isinstance(step.get("command"), str) else []
    if isinstance(literals, list):
        texts += [t for t in literals if isinstance(t, str)]
    return texts


def _names_shard(text: str, check_id: str) -> bool:
    token = re.escape(check_id)
    if re.search(rf"admitted:\s*{token}(?![\w-])", text):
        return True
    return "load_entries" in text and re.search(rf"""(['"]){token}\\?\1""", text) is not None


def premerge_walk_shard(ctx: Ctx) -> list[str]:
    steps = ctx.plan.get("verification_plan")
    if not isinstance(steps, list):
        return []
    steps = [s for s in steps if isinstance(s, dict)]
    in_scope = {r["file"] for r in ctx.scope if r["action"] == "Create"}
    lines = []
    for graduate in steps:
        check_id = graduate.get("graduation_check_id")
        if graduate.get("graduation") != "graduate" or not isinstance(check_id, str) or not check_id:
            continue
        rel = f"{role_rel('verification_registry')}entries/{check_id}.yaml"
        if (ctx.root / rel).is_file() or rel in in_scope:
            continue
        for step in steps:
            if step is graduate or step.get("after_merge") is True:
                continue
            if any(_names_shard(text, check_id) for text in _step_texts(step)):
                lines.append(
                    f"verification_plan step {step.get('step')} asserts shard {check_id}, which only the graduation walk "
                    f"writes after every pre-merge step passes; put {rel} in scope as Create, move the step to "
                    "post-deploy with after_merge true and an after_merge_reason, or drop the assertion"
                )
    return lines


_TEST_PATH = re.compile(r"tests/[\w./-]+?\.py(?![\w])")
_SKIPPED_NAMES = frozenset({"__init__.py", "conftest.py"})


def _governed_homes(ctx: Ctx) -> dict[str, str | None]:
    """Governed source -> repo-relative coverage home (None when the mirror map gives none)."""
    from scripts import test_coverage_checker as tcc  # noqa: PLC0415

    homes: dict[str, str | None] = {}
    roots = require_source_roots(ctx.root)
    planned = frozenset((tcc.ROOT / r["file"]).resolve() for r in ctx.scope if r["action"] == "Create")
    for row in ctx.scope:
        file = row["file"]
        if not file.endswith(".py"):
            continue
        if row["action"] == "Modify":
            governed = bool(tcc.get_changed_source_files(files=[file], root=ctx.root))
        elif row["action"] == "Create":
            governed = path_to_module(file, roots) is not None and PurePosixPath(file).name not in _SKIPPED_NAMES
        else:
            continue
        if not governed:
            continue
        home = tcc.map_source_to_test(tcc.ROOT / file, planned=planned)
        try:
            homes[file] = home.resolve().relative_to(tcc.ROOT.resolve()).as_posix() if home is not None else None
        except ValueError:
            homes[file] = None
    return homes


def _under(rel: str, home: str) -> bool:
    return rel == home or rel.startswith(home + "/")


def _home_exists(ctx: Ctx, home: str) -> bool:
    path = ctx.root / home
    if home.endswith(".py"):
        return path.is_file()
    return path.is_dir() and any(path.rglob("test_*.py"))


def coverage_home_missing(ctx: Ctx) -> list[str]:
    lines = []
    for source, home in _governed_homes(ctx).items():
        if home is None or _home_exists(ctx, home):
            continue
        if any(r["action"] == "Create" and _under(r["file"], home) for r in ctx.scope):
            continue
        lines.append(
            f"coverage home missing: {source} maps to {home}, which does not exist and has no Create row; "
            f"put {home} in scope as a Create row"
        )
    return lines


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [t for v in node.values() for t in _strings(v)]
    if isinstance(node, list):
        return [t for v in node for t in _strings(v)]
    return []


def _manifest_without_def(ctx: Ctx, source: str) -> bool:
    if not source.endswith("/_manifest.py"):
        return False
    try:
        tree = ast.parse((ctx.root / source).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return False
    return not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in tree.body)


def coverage_home_unscoped(ctx: Ctx) -> list[str]:
    obligations = ctx.plan.get("test_obligations")
    if not isinstance(obligations, list):
        return []
    homes = _governed_homes(ctx)
    text = "\n".join(_strings(ctx.plan))
    lines, seen = [], set()
    for row in obligations:
        if not isinstance(row, dict) or not isinstance(row.get("source"), str):
            continue
        source = row["source"]
        home = homes.get(source)
        if home is None or source in seen or _manifest_without_def(ctx, source):
            continue
        tests = [
            t for key in ("test_selector", "command") if isinstance(row.get(key), str) for t in _TEST_PATH.findall(row[key])
        ]
        if not tests or any(_under(t, home) for t in tests):
            continue
        if any(_under(r["file"], home) for r in ctx.scope) or re.search(re.escape(home) + r"\s+kept", text):
            continue
        seen.add(source)
        lines.append(
            f"coverage home unscoped: {source} maps to {home}, but its test obligation names {tests[0]} and {home} "
            f'is neither in scope nor named kept; put {home} in scope, or write "{home} kept" when existing tests '
            "reach the new lines"
        )
    return lines


def frozen_companions(ctx: Ctx) -> list[str]:
    lines = []
    for rule in ctx.frozen:
        source = str(rule.get("source", ""))
        for row in ctx.scope:
            if fnmatch.fnmatchcase(row["file"], source):
                lines.append(f"{row['file']}: {rule.get('test')} breaks when {rule.get('breaks_when')}")
    return lines
