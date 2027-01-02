"""reference_hits: terms, the whole-tree pass, ranking, caps and head code as data."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.checks._source_roots import SourceRoot, require_source_roots
from scripts.personas import reference_hits as R
from src.persona_backends import read_input

ROOTS = tuple(SourceRoot(d) for d in ("scripts", "src", "packages/ontheloop-py/src/ontheloop"))

OLD = "def kept(x):\n    return 1\n\n\ndef removed_helper():\n    return 2\n\n\ndef changed_function():\n    return 3\n"
NEW = (
    "def kept(x):\n    return 1\n\n\ndef changed_function():\n    return 4\n\n\n"
    "def __dunder__():\n    return 5\n\n\ndef tiny():\n    return 6\n"
)


def _write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, data in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def _run(
    root: Path, files: list[dict[str, Any]], base: dict[str, Any], scope: str = "", plan: str | None = None
) -> dict[str, Any]:
    return json.loads(R.reference_hits(root, files, base, scope, ROOTS, plan))


def _terms(doc: dict[str, Any]) -> dict[str, Any]:
    return {t["term"]: t for t in doc["terms"]}


def test_reference_hits_find_references_outside_the_bundle(tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    _write(
        tmp_path / "snap",
        {
            "src/pkg/mod.py": NEW,
            "src/pkg/user.py": "from src.pkg.mod import changed_function\nchanged_function()\n",
            "docs/guide.md": "the file src/pkg/mod.py calls changed_function\n",
            "src/pkg/boom.py": f"open({str(marker)!r}, 'w').write('ran')\n",
        },
    )
    files = [{"filename": "src/pkg/mod.py", "status": "modified"}]
    scope = "=== src/pkg/mod.py ===\n" + NEW + "\n\n=== src/pkg/user.py ===\nx"
    doc = _run(tmp_path / "snap", files, {"src/pkg/mod.py": OLD}, scope)
    terms = _terms(doc)
    hits = {h["path"]: h["in_bundle"] for h in terms["changed_function"]["hits"]}
    assert hits["src/pkg/user.py"] is True and hits["docs/guide.md"] is False
    assert {h["path"] for h in terms["src/pkg/mod.py"]["hits"]} >= {"docs/guide.md"}
    assert {h["path"] for h in terms["src.pkg.mod"]["hits"]} == {"src/pkg/user.py"}
    assert not marker.exists()


def test_reference_hits_terms_and_skips(tmp_path: Path, monkeypatch: Any) -> None:
    _write(
        tmp_path / "snap",
        {
            "src/pkg/mod.py": NEW,
            "src/pkg/big.txt": "removed_helper " + "x" * (R.MAX_FILE_BYTES + 1),
            "src/pkg/bin.dat": b"\x00removed_helper",
            "src/pkg/latin.txt": b"removed_helper \xff",
            "docs/plans/PLAN-x.yaml": "removed_helper changed_function\n",
            ".git/config": "removed_helper\n",
            "src/pkg/user.py": "removed_helper()\nkept(1)\ntiny()\n__dunder__()\n",
        },
    )
    files = [{"filename": "src/pkg/mod.py", "status": "modified"}]
    doc = _run(tmp_path / "snap", files, {"src/pkg/mod.py": OLD}, plan="docs/plans/PLAN-x.yaml")
    terms = _terms(doc)
    assert terms["removed_helper"]["kind"] == "removed_symbol" and terms["changed_function"]["kind"] == "symbol"
    assert "kept" not in terms and "tiny" not in terms and "__dunder__" not in terms
    assert [h["path"] for h in terms["removed_helper"]["hits"]] == ["src/pkg/user.py"]
    assert doc["files_skipped"] >= 4
    monkeypatch.setattr(R, "MAX_HITS_PER_TERM", 2)
    _write(tmp_path / "snap", {f"docs/many{i}.md": "changed_function\n" for i in range(5)})
    capped = _terms(_run(tmp_path / "snap", files, {"src/pkg/mod.py": OLD}))["changed_function"]
    assert len(capped["hits"]) == 2 and capped["truncated"] is True
    monkeypatch.setattr(R, "MAX_TERMS", 1)
    assert len(_run(tmp_path / "snap", files, {"src/pkg/mod.py": OLD})["terms"]) == 1


def test_code_callers_survive_plan_history(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(R, "MAX_HITS_PER_TERM", 3)
    plans = {f"docs/plans/PLAN-{i}.yaml": "changed_function here\n" for i in range(10)}
    _write(tmp_path / "snap", {"src/pkg/mod.py": NEW, "tests/test_mod.py": "changed_function()\n", **plans})
    files = [{"filename": "src/pkg/mod.py", "status": "modified"}]
    hits = _terms(_run(tmp_path / "snap", files, {"src/pkg/mod.py": OLD}))["changed_function"]["hits"]
    paths = [h["path"] for h in hits]
    assert paths[0] == "src/pkg/mod.py" and "tests/test_mod.py" in paths and paths.index("tests/test_mod.py") < 2
    assert hits and sum(p.startswith("docs/plans/") for p in paths) <= 1


def test_dropped_terms_are_counted_and_old_names_are_kept_first(tmp_path: Path, monkeypatch: Any) -> None:
    fresh = "class FreshName:\n    def fresh_method(self):\n        return 1\n"
    _write(tmp_path / "snap", {"src/edited.py": NEW, "src/fresh.py": fresh, "src/new.py": "", "src/broken.py": "def (\n"})
    files = [
        {"filename": "src/a_gone.py", "status": "removed"},
        {"filename": "docs/guide.md", "status": "modified"},
        {"filename": "src/broken.py", "status": "modified"},
        {"filename": "src/edited.py", "status": "modified"},
        {"filename": "src/fresh.py", "status": "added"},
        {"filename": "src/new.py", "previous_filename": "src/old.py", "status": "renamed"},
        {"filename": "src/z_gone.py", "status": "removed"},
    ]
    base = {
        "src/edited.py": OLD,
        "src/a_gone.py": "def went_with_its_file():\n    return 1\n\n\ndef changed_function():\n    return 1\n",
        "src/old.py": "",
        "src/z_gone.py": "def changed_function():\n    return 1\n",
    }
    full = _run(tmp_path / "snap", files, base)
    assert full["terms_not_searched"] == {}
    order = [t["term"] for t in full["terms"]]
    assert (order[0], order[-1]) == ("src/a_gone.py", "fresh_method")
    best_first = [
        ["removed_helper"],
        ["src/a_gone.py", "src.a_gone", "src/old.py", "src/z_gone.py", "src.z_gone"],
        ["changed_function"],
        ["docs/guide.md", "src/broken.py", "src.broken", "src/edited.py", "src.edited", "src/new.py", "src.new"],
        ["src/fresh.py", "src.fresh"],
        ["went_with_its_file"],
        ["FreshName", "fresh_method"],
    ]
    assert sorted(order) == sorted(t for group in best_first for t in group)
    kinds = {t["term"]: t["kind"] for t in full["terms"]}
    kept: list[str] = []
    for group in best_first:
        kept += group
        monkeypatch.setattr(R, "MAX_TERMS", len(kept))
        doc = _run(tmp_path / "snap", files, base)
        assert [t["term"] for t in doc["terms"]] == [t for t in order if t in kept]
        left = [kinds[t] for t in order if t not in kept]
        assert doc["terms_not_searched"] == {k: left.count(k) for k in set(left)}


def test_a_list_over_the_read_limit_can_be_read_in_full(tmp_path: Path) -> None:
    names = [f"changed_function_{i:03d}" for i in range(R.MAX_TERMS + 50)]
    _write(tmp_path / "snap", {"src/mod.py": "".join(f"def {n}():\n    return 1\n\n\n" for n in names)})
    _write(tmp_path / "snap", {f"tests/{'long_folder_name_' * 4}/test_{i}.py": "\n".join(names) for i in range(20)})
    files = [{"filename": "src/mod.py", "status": "added"}]
    text = R.reference_hits(tmp_path / "snap", files, {}, "", ROOTS)
    assert len(text) > 2 * read_input.READ_CAP_BYTES
    served: list[str] = []
    while True:
        ask = {"blob": "reference_hits", "mode": "lines", "start": len(served) + 1}
        *rows, last = read_input.serve(json.dumps(ask), {"reference_hits": text}).split("\n")
        cut = rows[-1].startswith("[truncated:")
        assert not cut or len(rows) > 1, "a line is over the read limit"
        served += [row.split(": ", 1)[1] for row in (rows[:-1] if cut else rows)]
        if not cut:
            break
    assert "\n".join(served) == text
    assert len(served) == R.MAX_TERMS + 2 and json.loads(text)["terms_not_searched"] == {"symbol": 52}


def test_a_package_file_is_named_by_its_import_name(tmp_path: Path) -> None:
    rel = "packages/ontheloop-py/src/ontheloop/paths/roots.py"
    init = "packages/ontheloop-py/src/ontheloop/paths/__init__.py"
    _write(
        tmp_path / "snap",
        {
            rel: NEW,
            init: "",
            "scripts/user.py": "from ontheloop.paths.roots import changed_function\n",
        },
    )
    files = [{"filename": rel, "status": "modified"}, {"filename": init, "status": "modified"}]
    doc = _run(tmp_path / "snap", files, {rel: OLD, init: ""})
    named = {t["term"]: t["source"] for t in doc["terms"] if t["kind"] == "module"}
    assert named == {"ontheloop.paths.roots": rel, "ontheloop.paths": init}
    assert [h["path"] for h in _terms(doc)["ontheloop.paths.roots"]["hits"]] == ["scripts/user.py"]


def test_a_from_package_import_counts_as_a_caller(tmp_path: Path) -> None:
    callers = {
        "scripts/plain.py": "x = 1\nfrom src.pkg import mod\n",
        "scripts/many_lines.py": "from src.pkg import (\n    other,\n    mod as renamed,\n)\n",
        "src/pkg/__init__.py": "def load():\n    from . import mod\n    return mod\n",
        "src/pkg/sibling.py": "from . import mod\n",
        "src/pkg/deep/below.py": "from .. import mod\n",
        "src/pkg/deep/across.py": "from ...pkg import mod\n",
        "tests/broken.py": "from src.pkg import mod\nsrc.pkg.mod\ndef (\n",
    }
    others = {
        "scripts/other_package.py": "from src.elsewhere import mod\n",
        "scripts/a_name_in_it.py": "from src.pkg.other import mod\n",
        "src/pkg/deep/same_name.py": "from . import mod\n",
        "src/pkg/too_far.py": "from .....src.pkg import mod\n",
        "tests/no_root.py": "from . import mod\n",
        "docs/guide.md": "from src.pkg import mod\n",
    }
    _write(tmp_path / "snap", {"src/pkg/mod.py": "LIMIT = 2\n", **callers, **others})
    files = [{"filename": "src/pkg/mod.py", "status": "modified"}, {"filename": "src/pkg/__init__.py", "status": "modified"}]
    doc = _run(tmp_path / "snap", files, {"src/pkg/mod.py": "LIMIT = 1\n"}, "=== scripts/plain.py ===\n")
    hits = {h["path"]: h["line"] for h in _terms(doc)["src.pkg.mod"]["hits"]}
    lines = [2, 3, 2, 1, 1, 1, 2]
    assert hits == dict(zip(callers, lines, strict=True))
    assert [h["in_bundle"] for h in _terms(doc)["src.pkg.mod"]["hits"] if h["path"] == "scripts/plain.py"] == [True]
    assert [t["term"] for t in doc["terms"]] == ["src/pkg/mod.py", "src.pkg.mod", "src/pkg/__init__.py", "src.pkg"]


def test_a_rootless_file_importing_from_a_package_is_listed(tmp_path: Path) -> None:
    _write(tmp_path / "snap", {"src/pkg/mod.py": "LIMIT = 2\n", "tests/test_mod.py": "import os\nfrom src.pkg import mod\n"})
    files = [{"filename": "src/pkg/mod.py", "status": "modified"}]
    doc = _run(tmp_path / "snap", files, {"src/pkg/mod.py": "LIMIT = 1\n"}, "")
    assert _terms(doc)["src.pkg.mod"]["hits"] == [{"path": "tests/test_mod.py", "line": 2, "in_bundle": False}]


def test_callers_rank_in_the_declared_order_with_the_package_after_src(tmp_path: Path) -> None:
    places = [
        "scripts/z.py",
        "src/y.py",
        "packages/ontheloop-py/src/ontheloop/x.py",
        "tests/w.py",
        ".github/v.yml",
        "a.md",
        "docs/plans/PLAN-u.yaml",
    ]
    _write(tmp_path / "snap", dict.fromkeys(places, "changed_function\n") | {"src/pkg/mod.py": NEW})
    files = [{"filename": "src/pkg/mod.py", "status": "modified"}]
    hits = _terms(_run(tmp_path / "snap", files, {"src/pkg/mod.py": OLD}))["changed_function"]["hits"]
    assert [h["path"] for h in hits if h["path"] != "src/pkg/mod.py"] == places
    assert require_source_roots(Path(__file__).resolve().parents[2]) == ROOTS
