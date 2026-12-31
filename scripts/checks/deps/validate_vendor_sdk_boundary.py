"""Vendor SDK import boundary (Decision 293, rec-5571).

Four legs over docs/contracts/import-boundary.yaml and .importlinter: packages (every directory holding Python under a
root package has __init__.py), families (each vendor family has its forbidden contract and nothing loosens it),
classification (every third-party import name is neutral or in exactly one family) and ratchet (the contracts'
exceptions never gain an edge, read at the merge base).
"""

from __future__ import annotations

import configparser
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from scripts.checks import _common, registry
from scripts.checks._source_roots import declared_source_roots, import_bases
from scripts.checks.contracts import _port_registry
from scripts.paths import role_rel

_BOUNDARY = "docs/contracts/import-boundary.yaml"
_PORTS = "docs/contracts/ports.yaml"
_LINTER = ".importlinter"
_SECTION = "importlinter:contract:vendor-sdk-freeze-"
_ALLOWED_KEYS = {
    "name",
    "type",
    "source_modules",
    "forbidden_modules",
    "ignore_imports",
    "allow_indirect_imports",
    "broken_contract_guidance",
}
_TOP_KEYS = {"root_packages", "include_external_packages"}
_GRAPH_SCRIPT = """
import importlib.util, json, sys
roots, bases = json.loads(sys.argv[1]), json.loads(sys.argv[2])
sys.path[:0] = bases
import grimp
dirs = {}
for p in roots:
    spec = importlib.util.find_spec(p)
    locs = list(spec.submodule_search_locations or []) if spec else []
    dirs[p] = locs[0] if locs else None
found = [p for p in roots if dirs[p]]
external = {}
if found:
    g = grimp.build_graph(*found, include_external_packages=True)
    for m in sorted(g.modules):
        top = m.split(".")[0]
        if top in roots or top in sys.stdlib_module_names:
            continue
        external[top] = sorted(set(external.get(top, [])) | set(g.find_modules_that_directly_import(m)))
json.dump({"dirs": dirs, "external": external}, sys.stdout)
"""


@dataclass
class _Snap:
    errs: list[str] = field(default_factory=list)
    present: bool = False
    boundary: dict | None = None
    cfg: configparser.ConfigParser | None = None
    roots: list[str] = field(default_factory=list)
    adapters: dict[str, str | None] = field(default_factory=dict)
    edges: dict[str, set[tuple[str, str]]] = field(default_factory=dict)


def _run(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, check=False
    )


class _Unreadable(Exception):
    """A file that cannot be read, which is never the same as one that is absent."""


def _git_error(proc: subprocess.CompletedProcess[str], what: str) -> str | None:
    if proc.returncode == 0:
        return None
    lines = proc.stderr.strip().splitlines() or ["no message"]
    return f"git {what} exited {proc.returncode} ({lines[-1]})"


def _read(root: Path, base: str | None, rel: str) -> str | None:
    """The text of one file in the work tree or at the base; None only when it is absent there."""
    if base is None:
        path = root / rel
        try:
            return path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError) as exc:
            raise _Unreadable(f"{rel} (HEAD) cannot be read: {exc}") from exc
    listed = _run(root, "ls-tree", "--full-tree", base, "--", rel)
    if error := _git_error(listed, "ls-tree"):
        raise _Unreadable(f"{rel} ({base}) cannot be read: {error}")
    if not listed.stdout:
        return None
    shown = _run(root, "show", f"{base}:{rel}")
    if error := _git_error(shown, "show"):
        raise _Unreadable(f"{rel} ({base}) cannot be read: {error}")
    return shown.stdout


def _lines(value: str | None) -> list[str]:
    return [x.strip() for x in value.strip().split("\n") if x.strip()] if value else []


def _str_lists(value: object) -> bool:
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(k, str) and isinstance(v, list) and v and all(isinstance(x, str) and x for x in v)
            for k, v in value.items()
        )
    )


def _parse_boundary(text: str, where: str) -> tuple[dict | None, list[str]]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, [f"{_BOUNDARY} ({where}) does not parse: {exc}"]
    if not isinstance(data, dict):
        return None, [f"{_BOUNDARY} ({where}) is not a mapping"]
    errs = []
    if not _str_lists(data.get("vendor_families")):
        errs.append(f"{_BOUNDARY} ({where}): vendor_families must map each family to a non-empty list of import names")
    if not (
        _str_lists(data.get("family_adapters")) and set(data["family_adapters"]) <= set(data.get("vendor_families") or {})
    ):
        errs.append(f"{_BOUNDARY} ({where}): family_adapters must map family names to lists of port.adapter ids")
    neutral = data.get("neutral_imports")
    if not (
        isinstance(neutral, dict)
        and neutral
        and all(isinstance(k, str) and isinstance(v, str) and v for k, v in neutral.items())
    ):
        errs.append(f"{_BOUNDARY} ({where}): neutral_imports must map each name to a one-line reason")
    return (None if errs else data), errs


def _parsed(text: str | None, rel: str, where: str) -> object:
    if text is None:
        raise ValueError(f"{rel} ({where}) is absent")
    try:
        return _port_registry.parse(text)
    except (yaml.YAMLError, ValueError) as exc:
        raise ValueError(f"{rel} ({where}) does not parse: {exc}") from exc


def _ports_adapters(text: str | None, status: str | None, base: str | None) -> tuple[dict[str, str | None], list[str]]:
    where = base or "HEAD"
    try:
        contract = _parsed(text, _PORTS, where)
        if not isinstance(contract, dict) or not isinstance(contract.get("ports"), list):
            raise ValueError(f"{_PORTS} ({where}) has no ports list")
        # A merge base from before rec-7808 has the build status inside the contract; the work tree may not.
        if base is None or not _port_registry.holds_build_status(contract):
            contract = _port_registry.join(contract, _parsed(status, role_rel(_port_registry.ROLE), where))
    except _port_registry.PortRegistryError as exc:
        return {}, [f"{_PORTS} ({where}): {exc}; no family_adapters id can be told from a stale entry"]
    except ValueError as exc:
        return {}, [f"{exc}; no family_adapters id can be told from a stale entry"]
    ports = contract["ports"]
    out: dict[str, str | None] = {}
    for port in ports:
        for adapter in port.get("adapters", []) if isinstance(port, dict) else []:
            if isinstance(adapter, dict) and adapter.get("status") == "implemented":
                out[f"{port.get('id')}.{adapter.get('id')}"] = adapter.get("location")
    return out, []


def _freeze_sections(cfg: configparser.ConfigParser) -> dict[str, dict[str, str]]:
    return {n[len(_SECTION) :]: dict(cfg[n]) for n in cfg.sections() if n.startswith(_SECTION)}


def _edge_pairs(value: str | None) -> list[tuple[str, str]]:
    return [(a.strip(), b.strip()) for a, _, b in (x.partition("->") for x in _lines(value))]


def _load(root: Path, base: str | None) -> _Snap:
    where = base or "HEAD"
    snap = _Snap()
    texts: dict[str, str | None] = {}
    for rel in (_BOUNDARY, _LINTER, _PORTS, role_rel(_port_registry.ROLE)):
        try:
            texts[rel] = _read(root, base, rel)
        except _Unreadable as exc:
            snap.errs.append(str(exc))
    if snap.errs:
        snap.present = True  # not shown to be absent, so never a first authoring
        return snap
    btxt, ltxt = texts[_BOUNDARY], texts[_LINTER]
    snap.present = btxt is not None
    if btxt is not None:
        snap.boundary, errs = _parse_boundary(btxt, where)
        snap.errs += errs
    if ltxt is None:
        snap.errs.append(f"{_LINTER} ({where}) is absent")
    else:
        cfg = configparser.ConfigParser()
        try:
            cfg.read_string(ltxt)
            snap.roots = _lines(dict(cfg["importlinter"]).get("root_packages")) if "importlinter" in cfg.sections() else []
            snap.edges = {f: set(_edge_pairs(s.get("ignore_imports"))) for f, s in _freeze_sections(cfg).items()}
            snap.cfg = cfg
        except (configparser.Error, ValueError) as exc:
            snap.errs.append(f"{_LINTER} ({where}) does not parse: {exc}")
        if snap.cfg is not None and not snap.roots:
            snap.errs.append(f"{_LINTER} ({where}) has no root_packages")
    snap.adapters, errs = _ports_adapters(texts[_PORTS], texts[role_rel(_port_registry.ROLE)], base)
    snap.errs += errs
    return snap


def _modname(path: str) -> str:
    mod = path.strip("/").replace("/", ".")
    for suffix in (".__init__.py", ".py"):
        if mod.endswith(suffix):
            return mod[: -len(suffix)]
    return mod


def _module_of(path: str, parents: list[str], roots: list[str]) -> str | None:
    for parent in parents:
        prefix = "" if parent == "." else parent + "/"
        if path.startswith(prefix):
            mod = _modname(path[len(prefix) :])
            if mod.split(".")[0] in roots:
                return mod
    return None


def _is_file_loc(loc: str) -> bool:
    return loc.endswith(".py") and not loc.endswith("__init__.py")


def _exempt(mod: str, loc: str | None, parents: list[str], roots: list[str]) -> bool:
    pm = _module_of(loc, parents, roots) if loc else None
    if pm is None or loc is None:
        return False
    return mod == pm if _is_file_loc(loc) else mod == pm or mod.startswith(pm + ".")


def _graph(root: Path, roots: list[str]) -> tuple[dict | None, list[str]]:
    bases = import_bases(root, declared_source_roots(root).roots)
    run = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            _GRAPH_SCRIPT,
            json.dumps(roots),
            json.dumps(bases),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if run.returncode != 0:
        return None, [f"import graph could not be built: {run.stderr.strip().splitlines()[-1:] or run.returncode}"]
    return json.loads(run.stdout), []


def _leg_packages(root: Path, dirs: dict[str, str | None]) -> tuple[list[str], int]:
    listed = _run(root, "ls-files", "-co", "--exclude-standard")
    if error := _git_error(listed, "ls-files"):
        return [f"the files cannot be listed: {error}; directories without __init__.py were not looked for"], 0
    tracked = {f for f in listed.stdout.splitlines() if (root / f).exists()}
    errs: list[str] = []
    seen: set[str] = set()
    for pkg, abs_dir in dirs.items():
        if not abs_dir:
            errs.append(f"root package {pkg} cannot be located; import-linter would not scan it")
            continue
        top = os.path.relpath(abs_dir, root).replace(os.sep, "/")
        for f in sorted(tracked):
            if not f.endswith(".py") or not f.startswith(top + "/") or "__pycache__" in f:
                continue
            d = os.path.dirname(f)
            while d and d not in seen:
                seen.add(d)
                if f"{d}/__init__.py" not in tracked:
                    errs.append(f"{d} holds Python but no __init__.py; import-linter skips it - add an empty __init__.py")
                if d == top:
                    break
                d = os.path.dirname(d)
    return errs, len(seen)


def _holds_linter_section(text: str) -> bool:
    shadow = configparser.ConfigParser()
    shadow.read_string(text)
    return "importlinter" in shadow.sections()


def _holds_linter_table(text: str) -> bool:
    tool = tomllib.loads(text).get("tool")
    return isinstance(tool, dict) and bool(tool.get("importlinter"))


def _shadow_errors(root: Path, rel: str, holds: Callable[[str], bool], found: str) -> list[str]:
    try:
        text = _read(root, None, rel)
        return [found] if text is not None and holds(text) else []
    except _Unreadable as exc:
        return [str(exc)]
    except (configparser.Error, ValueError) as exc:
        return [f"{rel} does not parse, so whether it shadows {_LINTER} is unknown: {exc}"]


def _leg_shadow(root: Path, cfg: configparser.ConfigParser) -> list[str]:
    errs: list[str] = []
    top = dict(cfg["importlinter"])
    for key in sorted(set(top) - _TOP_KEYS):
        errs.append(f"{_LINTER} [importlinter] key {key} is outside the allowlist {sorted(_TOP_KEYS)}")
    if top.get("include_external_packages", "").strip().lower() != "true":
        errs.append(f"{_LINTER} [importlinter] include_external_packages must be True")
    cfg_found = "setup.cfg holds [importlinter]; import-linter reads it before .importlinter - remove it"
    toml_found = "pyproject.toml holds [tool.importlinter]; it would shadow .importlinter - remove it"
    errs += _shadow_errors(root, "setup.cfg", _holds_linter_section, cfg_found)
    return errs + _shadow_errors(root, "pyproject.toml", _holds_linter_table, toml_found)


def _leg_contract(fam: str, names: list[str], sec: dict[str, str], roots: list[str]) -> list[str]:
    errs = [
        f"vendor-sdk-freeze-{fam} option {key} is outside the allowlist; remove it" for key in sorted(set(sec) - _ALLOWED_KEYS)
    ]
    if sec.get("type", "").strip() != "forbidden":
        errs.append(f"vendor-sdk-freeze-{fam} type must be forbidden")
    if sorted(_lines(sec.get("forbidden_modules"))) != sorted(names):
        errs.append(f"vendor-sdk-freeze-{fam} forbidden_modules must equal vendor_families[{fam}] {sorted(names)}")
    if sorted(_lines(sec.get("source_modules"))) != sorted(roots):
        errs.append(f"vendor-sdk-freeze-{fam} source_modules must equal root_packages {sorted(roots)}")
    if sec.get("allow_indirect_imports", "").strip().lower() != "true":
        errs.append(f"vendor-sdk-freeze-{fam} allow_indirect_imports must be True")
    for line in _lines(sec.get("ignore_imports")):
        if "*" in line or "->" not in line:
            errs.append(f"vendor-sdk-freeze-{fam} ignore_imports entry '{line}' must be one importer -> package, no wildcard")
    return errs


def _leg_adapters(bd: dict, snap: _Snap) -> list[str]:
    errs: list[str] = []
    for fam, adapter_ids in bd["family_adapters"].items():
        for aid in adapter_ids:
            loc = snap.adapters.get(aid)
            if aid not in snap.adapters:
                errs.append(f"family_adapters[{fam}] lists {aid}, not an implemented adapter in {_PORTS}; stale entry")
            elif loc and _module_of(loc, ["."], snap.roots) in snap.roots:
                errs.append(f"family_adapters[{fam}] adapter {aid} location is a whole root package; narrow it")
    return errs


def _leg_families(root: Path, snap: _Snap) -> list[str]:
    cfg, bd = snap.cfg, snap.boundary
    if cfg is None or bd is None:
        return []
    errs = _leg_shadow(root, cfg)
    sections = _freeze_sections(cfg)
    for fam in sorted(set(sections) - set(bd["vendor_families"])):
        errs.append(f"{_LINTER} contract vendor-sdk-freeze-{fam} has no family in vendor_families")
    for fam, names in bd["vendor_families"].items():
        if fam not in sections:
            errs.append(f"vendor family {fam} has no {_LINTER} contract vendor-sdk-freeze-{fam}")
        else:
            errs += _leg_contract(fam, names, sections[fam], snap.roots)
    return errs + _leg_adapters(bd, snap)


def _leg_classification(snap: _Snap, external: dict[str, list[str]]) -> list[str]:
    bd = snap.boundary or {}
    neutral = set(bd.get("neutral_imports", {}))
    owners: dict[str, list[str]] = {}
    for fam, names in bd.get("vendor_families", {}).items():
        for name in names:
            owners.setdefault(name, []).append(fam)
    errs = []
    for name, importers in sorted(external.items()):
        homes = len(owners.get(name, [])) + (name in neutral)
        if homes == 0:
            errs.append(
                f"third-party import {name} is unclassified (imported by {', '.join(importers[:5])}); put it behind an "
                "adapter and ask the operator to approve it as neutral or add its family"
            )
        elif homes > 1:
            errs.append(f"third-party import {name} is in more than one of neutral_imports and the families; keep one")
    return errs


def _moves(root: Path, base: str) -> tuple[list[tuple[str, str]], str | None]:
    """The renames and copies since base, and why they could not be read (then the list is empty)."""
    located = _run(root, "rev-parse", "--git-path", "index")
    if error := _git_error(located, "rev-parse"):
        return [], error
    idx = located.stdout.strip()
    idx_path = Path(idx) if os.path.isabs(idx) else root / idx
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir) / "index"
        if idx_path.exists():
            shutil.copy(idx_path, tmp)
        env = {**os.environ, "GIT_INDEX_FILE": str(tmp)}
        if error := _git_error(_run(root, "add", "-A", env=env), "add"):
            return [], error
        diff = _run(root, "diff", "--cached", "-M", "-C", "--name-status", base, env=env)
    if error := _git_error(diff, "diff"):
        return [], error
    rows = [line.split("\t") for line in diff.stdout.splitlines()]
    return [(r[1], r[2]) for r in rows if len(r) == 3 and r[0][:1] in ("R", "C")], None


def _kind_kept(old: str, new: str) -> bool:
    return _is_file_loc(old) == _is_file_loc(new)


def _ratchet_removals(base_snap: _Snap, head: _Snap) -> list[str]:
    bfam = (base_snap.boundary or {}).get("vendor_families", {})
    hfam = (head.boundary or {}).get("vendor_families", {})
    errs = [
        f"vendor family {fam} was removed; only a new Decision may remove a family" for fam in sorted(set(bfam) - set(hfam))
    ]
    for fam, names in bfam.items():
        gone = set(names) - set(hfam.get(fam, names))
        if gone:
            errs.append(f"vendor family {fam} dropped names {sorted(gone)}; only a new Decision may")
    errs += [
        f"contract vendor-sdk-freeze-{fam} was removed; restore it" for fam in sorted(set(base_snap.edges) - set(head.edges))
    ]
    return errs + [
        f"root package {pkg} was removed from {_LINTER}; restore it" for pkg in sorted(set(base_snap.roots) - set(head.roots))
    ]


def _ratchet_adapters(base_snap: _Snap, head: _Snap, moves: list[tuple[str, str]]) -> list[str]:
    errs: list[str] = []
    hadapters = (head.boundary or {}).get("family_adapters", {})
    for fam, ids in (base_snap.boundary or {}).get("family_adapters", {}).items():
        widened_by_entry = ids != hadapters.get(fam, ids)
        for aid in ids:
            old, new = base_snap.adapters.get(aid), head.adapters.get(aid)
            if old == new or widened_by_entry:
                continue
            moved = (
                old is not None
                and new is not None
                and _kind_kept(old, new)
                and any(
                    (o == old and n == new) or (not _is_file_loc(old) and o.startswith(old) and n.startswith(new))
                    for o, n in moves
                )
            )
            if not moved:
                errs.append(
                    f"adapter {aid} location changed from {old} to {new} without a git-detected move or a "
                    "family_adapters change; widening an adapter location needs operator approval"
                )
    return errs


def _ratchet_edges(base_snap: _Snap, head: _Snap, moves: list[tuple[str, str]], parents: list[str]) -> list[str]:
    errs: list[str] = []
    claimed: dict[tuple[str, str], str] = {}
    adapters = (base_snap.boundary or {}).get("family_adapters", {})
    for fam, hedges in sorted(head.edges.items()):
        bedges = base_snap.edges.get(fam, set())
        locs = [base_snap.adapters.get(a) for a in adapters.get(fam, [])]
        for imp, pkg in sorted(hedges - bedges):
            if any(_exempt(imp, loc, parents, base_snap.roots) for loc in locs):
                continue
            sources = [_module_of(o, parents, base_snap.roots) for o, n in moves if _module_of(n, parents, head.roots) == imp]
            src = next((s for s in sources if s and (s, pkg) in bedges and (s, pkg) not in hedges), None)
            if src is None:
                errs.append(
                    f"vendor-sdk-freeze-{fam} gained exception {imp} -> {pkg}; exceptions never grow - put the call behind "
                    "a registered adapter, never add an exception"
                )
            elif claimed.get((src, pkg), imp) != imp:
                errs.append(
                    f"exception {src} -> {pkg} funds two moved importers, {claimed[(src, pkg)]} and {imp}; "
                    "one exception never funds two"
                )
            else:
                claimed[(src, pkg)] = imp
    return errs


def _leg_ratchet(root: Path, base: str, head: _Snap, base_snap: _Snap, parents: list[str]) -> list[str]:
    errs = _ratchet_removals(base_snap, head)
    moves, error = _moves(root, base)
    if error:
        return [*errs, f"move detection failed: {error}; the adapter-location and exception ratchets were not evaluated"]
    return errs + _ratchet_adapters(base_snap, head, moves) + _ratchet_edges(base_snap, head, moves, parents)


@registry.register("validate_vendor_sdk_boundary", owner="platform")
def validate_vendor_sdk_boundary(failed: list[str], root: Path | None = None) -> None:
    """Hold Decision 293: vendor SDKs imported only by adapters, exceptions never grow, every name classified."""
    root = root if root is not None else _common.ROOT
    print("\n=== Vendor SDK import boundary (Decision 293) ===")
    head = _load(root, None)
    errs = list(head.errs)
    if head.boundary is None and head.present is False:
        errs.append(f"{_BOUNDARY} is absent")
    parents: list[str] = ["."]
    unread = "the boundary files did not load" if errs else None
    if not errs:
        graph, gerrs = _graph(root, head.roots)
        errs += gerrs
        if graph is not None:
            parents = sorted(
                {os.path.relpath(os.path.dirname(d), root).replace(os.sep, "/") for d in graph["dirs"].values() if d}
            )
            pkg_errs, dir_count = _leg_packages(root, graph["dirs"])
            errs += pkg_errs + _leg_families(root, head) + _leg_classification(head, graph["external"])
            registry.examined(dir_count + len(graph["external"]), unit="directories and import names")
            if errs:
                unread = "an earlier leg failed"
            else:
                errs += _ratchet_phase(root, head, parents)
        else:
            unread = "the import graph could not be built"
    if unread:
        _skip_ratchet(f"{unread}; the ratchet leg did not run")
    for err in errs:
        print(f"  FAIL: {err}")
        failed.append(f"Vendor SDK boundary: {err}")


def _skip_ratchet(reason: str) -> None:
    registry.skipped(reason)
    print(f"  SKIP: {reason} (ratchet leg)")


def _ratchet_phase(root: Path, head: _Snap, parents: list[str]) -> list[str]:
    try:
        base = _common.status_diff_base(root)
    except RuntimeError as exc:
        return [f"diff base could not be resolved: {exc}"]
    if base is None:
        _skip_ratchet("no diff base resolves; the ratchet leg needs one")
        return []
    base_snap = _load(root, base)
    if not base_snap.present:
        _skip_ratchet("first authoring: no boundary at base")
        return []
    if base_snap.errs:
        return base_snap.errs
    return _leg_ratchet(root, base, head, base_snap, parents)
