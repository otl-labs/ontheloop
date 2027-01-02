"""Every module that ships loads in a folder that holds no project: a command runs there before its project exists."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from scripts.checks import _common
from scripts.checks._source_roots import import_bases, path_to_module, python_files, require_source_roots
from scripts.checks.contracts import release_table
from scripts.paths import ENV_VAR

_LOAD = """
import importlib, json, sys
failed = {}
for name in json.load(sys.stdin):
    try:
        importlib.import_module(name)
    except BaseException as exc:
        failed[name] = f"{type(exc).__name__}: {exc}"
with open("failed.json", "w", encoding="utf-8") as out:
    json.dump(failed, out)
"""


def _load_in(folder: Path, names: list[str], *extra_bases: str) -> dict[str, str]:
    """What each module that cannot be loaded there raised. One fresh interpreter loads them all."""
    bases = [*extra_bases, *import_bases(_common.ROOT, require_source_roots(_common.ROOT))]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(bases)}
    env.pop(ENV_VAR, None)
    done = subprocess.run(
        [sys.executable, "-c", _LOAD],
        input=json.dumps(names),
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    return json.loads((folder / "failed.json").read_text(encoding="utf-8"))


def _shipped_modules() -> list[str]:
    """Without the __main__ modules, which are programs: loading one runs it."""
    table, roots = release_table.load(_common.ROOT / release_table.CONTRACT_REL), require_source_roots(_common.ROOT)
    rels = [p.relative_to(_common.ROOT).as_posix() for p in python_files(_common.ROOT) if p.name != "__main__.py"]
    rows = {rel: table.resolve(rel) for rel in rels}
    shipped = [rel for rel, row in rows.items() if row and any(b != "repository_only" for b in row.parts or (row.bucket,))]
    return [name for rel in shipped if (name := path_to_module(rel, roots))]


def test_every_shipped_module_loads_outside_any_project(tmp_path: Path) -> None:
    names = _shipped_modules()
    assert {"scripts.north_star_shortlist", "scripts.paths", "src.common.ducklake_reader_client"} <= set(names)
    assert _load_in(tmp_path, names) == {}


def test_a_module_that_asks_for_its_project_at_import_is_named(tmp_path: Path) -> None:
    (tmp_path / "asks_early.py").write_text('from scripts.paths import role\nX = role("decisions_index")\n', encoding="utf-8")
    failed = _load_in(tmp_path, ["asks_early", "scripts.paths"], str(tmp_path))
    assert list(failed) == ["asks_early"] and failed["asks_early"].startswith("ProjectRootNotFound: ")
