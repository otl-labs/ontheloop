"""The truncated-listing fallback (rec-6325): declared byte-identical folder moves are paired, not counted."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.paths import contract_rel, role_rel
from scripts.personas import move_listing, resolve_pr, route
from scripts.session import merge_checks

ROOT = Path(__file__).resolve().parents[2]
PLAN = "docs/plans/PLAN-mv.yaml"
PLAN2 = "docs/plans/PLAN-mv2.yaml"
MOVE_PLAN = {
    "scope": [
        {"file": "data/old/", "action": "Delete", "moved_to": "data/new/"},
        {"file": "data/new/", "action": "Create"},
    ]
}


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()  # noqa: S324 - a git object id, not a security digest


def _blob(path: str, text: str, mode: str = "100644") -> dict[str, str]:
    return {"path": path, "mode": mode, "type": "blob", "sha": _sha(text)}


class Github:
    """Fake trees and blobs endpoints; plans are served through the fetch_text argument."""

    def __init__(self, base: list[Any], head: list[Any], blobs: dict[str, bytes] | None = None) -> None:
        self.trees = {"base": base, "head": head}
        self.blobs = blobs or {}
        self.calls: list[str] = []
        self.truncated: Any = False
        self.status = 200

    def request(self, method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        self.calls.append(url)
        if "/git/trees/" in url:
            sha = url.split("/git/trees/")[1].split("?")[0]
            return self.status, json.dumps({"tree": self.trees[sha], "truncated": self.truncated}).encode()
        sha = url.rsplit("/", 1)[1]
        if sha not in self.blobs:
            return 404, b""
        return 200, self.blobs[sha]


def _moved(n: int) -> tuple[list[Any], list[Any]]:
    base = [_blob(f"data/old/f{i}.txt", f"t{i}") for i in range(n)]
    head = [_blob(f"data/new/f{i}.txt", f"t{i}") for i in range(n)]
    return base, head


def _fetch(plans: dict[str, str]) -> Any:
    return lambda repo, path, ref, token: plans.get(path)


def _text(plan: Any = MOVE_PLAN) -> str:
    return yaml.safe_dump(plan)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    src = yaml.safe_load((ROOT / contract_rel("implement-scope-boundary.yaml")).read_text(encoding="utf-8"))
    row = src["sanction_rows"]["declared_directory_move"]
    for rel, doc in (
        (contract_rel("implement-scope-boundary.yaml"), {"sanction_rows": {"declared_directory_move": row}}),
        (role_rel("executor_capabilities"), {"boundary_patterns": ["risk_scoring"]}),
    ):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(yaml.safe_dump(doc), encoding="utf-8")
    return tmp_path


def _list(
    gh: Github, root: Path, compare: list[dict[str, Any]] | None = None, plans: dict[str, str] | None = None, **kw: Any
) -> tuple[list[dict[str, Any]], bool]:
    plans = {PLAN: _text()} if plans is None else plans
    return move_listing.listing(
        "o/r",
        compare or [{"filename": "x", "status": "modified"}],
        "base",
        "head",
        "t",
        root,
        kw.pop("limit", 300),
        _fetch(plans),
        kw.pop("parse_plan", route.parse_plan),
        route.PLAN_PATH,
        kw.pop("patches", False),
    )


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(gh: Github) -> Github:
        monkeypatch.setattr(resolve_pr, "request", gh.request)
        return gh

    return install


def _small() -> tuple[list[Any], list[Any]]:
    base, head = _moved(3)
    return base, [*head, _blob(PLAN, "plan")]


def test_declared_move_pairs_do_not_count_to_compare_limit(root: Path, github: Any) -> None:
    base, head = _moved(400)
    edits_base = [_blob(f"docs/e{i}.md", f"a{i}") for i in range(5)]
    edits_head = [_blob(f"docs/e{i}.md", f"b{i}") for i in range(5)]
    extra = [
        {"path": "vendor/sub", "mode": "160000", "type": "commit", "sha": "c" * 40},
        {"path": "data", "mode": "040000", "type": "tree", "sha": "d" * 40},
    ]
    gh = github(Github(base + edits_base + extra, head + edits_head + extra + [_blob(PLAN, "plan")]))
    compare = [
        {"filename": f"data/new/f{i}.txt", "status": "renamed", "previous_filename": f"data/old/f{i}.txt"} for i in range(295)
    ]
    compare += [{"filename": f"docs/e{i}.md", "status": "modified", "patch": "GH"} for i in range(5)]
    files, unknown = _list(gh, root, compare)
    assert unknown is False
    names = [f["filename"] for f in files]
    assert names == sorted(names)
    moved = [f for f in files if f["status"] == move_listing.MOVED_UNCHANGED]
    assert moved == [{"filename": "data/new/", "previous_filename": "data/old/", "status": "moved_unchanged", "count": 400}]
    kept = [f for f in files if f["filename"].startswith("docs/e")]
    assert len(kept) == 5 and all(f.get("patch") == "GH" for f in kept)
    assert len(files) == 7
    assert route.MOVED_UNCHANGED == move_listing.MOVED_UNCHANGED


def test_residual_over_limit_stays_unknown(root: Path, github: Any) -> None:
    base, head = _small()
    edits_base = [_blob(f"docs/e{i}.md", f"a{i}") for i in range(5)]
    edits_head = [_blob(f"docs/e{i}.md", f"b{i}") for i in range(5)]
    gh = github(Github(base + edits_base, head + edits_head))
    assert _list(gh, root, limit=7)[1] is False
    assert _list(gh, root, limit=6)[1] is True


def test_truncated_tree_stays_unknown(root: Path, github: Any) -> None:
    base, head = _small()
    gh = github(Github(base, head))
    assert _list(gh, root)[1] is False
    for value in (True, "false", None):
        gh.truncated = value
        assert _list(gh, root)[1] is True


def test_tree_read_failure_stays_unknown(root: Path, github: Any) -> None:
    base, head = _small()
    gh = github(Github(base, head))
    gh.status = 500
    assert _list(gh, root)[1] is True
    gh.status = 200
    for bad in (
        {"path": "p", "mode": "100644", "type": "blob"},
        {"path": "p", "mode": "100644", "type": "weird", "sha": "a" * 40},
        {"path": "p", "mode": "100644", "sha": "a" * 40},
        {"path": 5, "mode": "100644", "type": "blob", "sha": "a" * 40},
    ):
        gh.trees["head"] = [*head, bad]
        assert _list(gh, root)[1] is True
    gh.trees["head"] = "not a list"
    assert _list(gh, root)[1] is True

    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("down")

    gh.trees["head"] = head
    assert _list(gh, root, parse_plan=boom)[1] is True


def test_undeclared_move_stays_unknown(root: Path, github: Any) -> None:
    base, head = _small()
    gh = github(Github(base, head))
    assert _list(gh, root, plans={PLAN: _text({"scope": [{"file": "a.py", "action": "Modify"}]})})[1] is True
    assert _list(gh, root, plans={PLAN: _text({"scope": "x"})})[1] is True


def test_refused_root_move_stays_unknown(root: Path, github: Any) -> None:
    base = [_blob(f"scripts/old/f{i}.py", f"t{i}") for i in range(3)]
    head = [_blob(f"scripts/new/f{i}.py", f"t{i}") for i in range(3)] + [_blob(PLAN, "plan")]
    plan = _text({"scope": [{"file": "scripts/old/", "action": "Delete", "moved_to": "scripts/new/"}]})
    gh = github(Github(base, head))
    assert _list(gh, root, plans={PLAN: plan})[1] is True


def test_missing_rule_stays_unknown(root: Path, tmp_path: Path, github: Any) -> None:
    base, head = _small()
    gh = github(Github(base, head))
    assert _list(gh, tmp_path / "empty")[1] is True
    (root / contract_rel("implement-scope-boundary.yaml")).write_text(yaml.safe_dump({"sanction_rows": {}}))
    assert _list(gh, root)[1] is True


def test_overlapping_moves_stay_unknown(root: Path, github: Any) -> None:
    base, head = _small()
    nested = _text({"scope": [{"file": "data/old/sub/", "action": "Delete", "moved_to": "data/other/"}]})
    gh = github(Github(base, [*head, _blob(PLAN2, "plan2")]))
    assert _list(gh, root, plans={PLAN: _text(), PLAN2: nested})[1] is True
    assert _list(gh, root, plans={PLAN: _text(), PLAN2: _text()})[1] is True


def test_unparseable_plan_declares_nothing(root: Path, github: Any) -> None:
    base, head = _small()
    gh = github(Github(base, head))
    assert _list(gh, root, plans={PLAN: "a: [unclosed"})[1] is True
    assert _list(gh, root, plans={})[1] is True


def test_moved_entry_routes_code_class(tmp_path: Path) -> None:
    (tmp_path / "docs/contracts").mkdir(parents=True)
    scope = yaml.safe_load((ROOT / route.SCOPE_CONTRACT).read_text(encoding="utf-8"))["sanction_rows"]
    (tmp_path / route.SCOPE_CONTRACT).write_text(
        yaml.safe_dump({"sanction_rows": {"implementing_plan_bookkeeping": scope["implementing_plan_bookkeeping"]}})
    )
    rows = [
        {"persona": p, "kind": "verdict", "implementation": {"status": "implemented"}} for p in merge_checks.PERSONA_CLASSES
    ]
    (tmp_path / route.PERSONAS_CONTRACT).write_text(yaml.safe_dump({"personas": rows, "fixture_kind": {"personas": []}}))
    entry = {"filename": "data/new/", "previous_filename": "data/old/", "status": "moved_unchanged", "count": 3}
    assert route.path_set([entry]) == {"data/new/", "data/old/"}
    routes = route.route([entry], False, False, "o/r", "h", "m", None, root=tmp_path)
    assert merge_checks.PERSONA_CLASSES["code_reviewer"] == "code" and "code_reviewer" in routes
    assert route.plan_files([entry]) == [] and route.fixture_paths([entry], False) == []
    assert route.fallback_drill([entry], False) is False


def test_patches_built_for_synthesized_entries(root: Path, github: Any) -> None:
    base, head = _small()
    base += [_blob("docs/gone.md", "one\ntwo\n")]
    head += [_blob("docs/new.md", "x\ny\n")]
    plan_text = "plan"
    blobs = {_sha("one\ntwo\n"): b"one\ntwo\n", _sha("x\ny\n"): b"x\ny\n", _sha(plan_text): plan_text.encode()}
    gh = github(Github(base, head, blobs))
    files, unknown = _list(gh, root, patches=True)
    by = {f["filename"]: f for f in files}
    assert unknown is False
    assert by["docs/new.md"]["status"] == "added" and by["docs/new.md"]["patch"].splitlines()[1:] == ["+x", "+y"]
    assert by["docs/gone.md"]["status"] == "removed" and "-one" in by["docs/gone.md"]["patch"]
    files, _ = _list(gh, root, patches=False)
    assert all("patch" not in f for f in files)


def test_patch_budget_and_bad_blob_omit_patch(root: Path, github: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    base, head = _small()
    big = "z" * (move_listing.BLOB_CAP + 1)
    base += [_blob("docs/big.md", "old"), _blob("docs/bin.md", "oldb"), _blob("docs/miss.md", "oldm")]
    head += [_blob("docs/big.md", big), _blob("docs/bin.md", "newb"), _blob("docs/miss.md", "newm")]
    head += [{"path": "sub", "mode": "160000", "type": "commit", "sha": "c" * 40}, _blob("docs/badsha.md", "q")]
    head[-1]["sha"] = "not-hex"
    blobs = {
        _sha("old"): b"old",
        _sha(big): big.encode(),
        _sha("oldb"): b"\xff\xfe",
        _sha("newb"): b"newb",
        _sha("oldm"): b"x",
    }
    gh = github(Github(base, head, blobs))
    files, unknown = _list(gh, root, patches=True)
    by = {f["filename"]: f for f in files}
    assert unknown is False
    for name in ("docs/big.md", "docs/bin.md", "docs/miss.md", "sub", "docs/badsha.md"):
        assert "patch" not in by[name]
    gh.calls.clear()
    many_head = head + [_blob(f"docs/m{i:03d}.md", f"m{i}") for i in range(150)]
    gh.trees["head"] = many_head
    gh.blobs.update({_sha(f"m{i}"): f"m{i}".encode() for i in range(150)})
    files, _ = _list(gh, root, patches=True)
    assert sum(1 for f in files if f.get("patch")) <= move_listing.MAX_PATCHES
    assert sum(1 for c in gh.calls if "/git/blobs/" in c) <= 2 * move_listing.MAX_PATCHES
    gh.calls.clear()
    clock = iter([0.0] + [1000.0] * 1000)
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    files, _ = _list(gh, root, patches=True)
    assert not any("/git/blobs/" in c for c in gh.calls) and all("patch" not in f for f in files)


def test_short_listing_never_reads_trees(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*a: Any, **k: Any) -> Any:
        raise AssertionError("tree read")

    monkeypatch.setattr(resolve_pr, "request", forbidden)
    short = {"files": [{"filename": f"a{i}", "status": "modified"} for i in range(99)], "merge_base_commit": {"sha": "m"}}
    monkeypatch.setattr(resolve_pr, "get_json", lambda path, token: short)
    files, unknown, merge_base = route.changed_files("o/r", "main", "h", "t")
    assert len(files) == 99 and unknown is False and merge_base == "m"
    pages = {1: 100, 2: 100, 3: 100}
    full = lambda path, token: {  # noqa: E731
        "files": [{"filename": f"f{i}", "status": "modified"} for i in range(pages[int(path.rsplit("page=", 1)[1])])]
    }
    monkeypatch.setattr(resolve_pr, "get_json", full)
    files, unknown, merge_base = route.changed_files("o/r", "main", "h", "t")
    assert len(files) == 300 and unknown is True and merge_base == ""
