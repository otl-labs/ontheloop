"""Mirror test for _zero_lock (rec-5941): synthetic two-commit repos under tmp_path, driven through the host check."""

from __future__ import annotations

import ast
import importlib
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from scripts.checks.contracts import release_table

lock = importlib.import_module("scripts.checks.hygiene._zero_lock")
host = importlib.import_module("scripts.checks.hygiene.validate_file_location_roots")
_REPO = Path(__file__).resolve().parents[3]
CLS_PATH = "docs/contracts/release-classification.yaml"
SA_PATH = "docs/contracts/structural-assumptions.yaml"
CLS = """directories:
  scripts/: core_engine
  packages/: core_engine
  docs/: repository_only
exact_only: [docs/contracts/]
"""
SITE = 'X = "docs/a.md"\n'
ROOT = "from pathlib import Path\n\nR = Path(__file__).parent.parent.parent\n"
BULK = "".join(f"def f{i}() -> int:\n    return {i}\n\n" for i in range(12))
PKG = "packages/ontheloop-py/src/ontheloop/paths"
TRACKED = {
    "docs/a.md": "x\n",
    "docs/b.md": "x\n",
    "scripts/zero/z.py": "x = 1\n",
    "scripts/hot/h.py": SITE + BULK,
    "scripts/hot/r.py": ROOT + BULK,
    "scripts/hot/sub/s.py": "x = 1\n",
    "scripts/cold/c.py": SITE + BULK,
    f"{PKG}/roots.py": "x = 1\n",
    f"{PKG}/other.py": "x = 1\n",
    "scripts/gone/g.py": SITE,
    CLS_PATH: CLS,
    SA_PATH: "structural_assumptions: []\n",
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _write(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        target = root / rel
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _commit(root: Path, msg: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", msg)


def _repo(tmp_path: Path, branch: dict[str, str | None], base: dict[str, str | None] | None = None) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(root, "config", key, value)
    _write(root, {**TRACKED, **(base or {})})
    _commit(root, "base")
    bare = root.parent / "origin.git"
    _git(root.parent, "init", "-q", "--bare", str(bare))
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "push", "-q", "origin", "main")
    _git(root, "fetch", "-q", "origin")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, branch)
    _commit(root, "branch")
    return root


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    host.registry.pop_declaration()
    host.validate_file_location_roots(failed, root=root)
    return failed


def _locks(failed: list[str]) -> list[str]:
    return [f for f in failed if f.startswith("zero lock:")]


@pytest.fixture(autouse=True)
def _no_push_context(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)


def test_offsetting_move_into_zero_directory_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/hot/h.py": BULK, "scripts/zero/z.py": SITE})
    failed = _run(root)
    assert not [f for f in failed if "rose" in f]
    (finding,) = _locks(failed)
    assert "scripts/zero" in finding and "gated repository paths" in finding and "scripts/zero/z.py:1" in finding


def test_root_moved_into_zero_directory_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/hot/r.py": None, "scripts/zero/r.py": ROOT + BULK})
    failed = _run(root)
    assert not [f for f in failed if "module-location roots rose" in f]
    (finding,) = _locks(failed)
    assert "scripts/zero" in finding and "module-location roots" in finding


def test_counters_lock_independently(tmp_path: Path) -> None:
    base = {"scripts/mix/m.py": ROOT}
    root = _repo(tmp_path, {"scripts/cold/c.py": BULK, "scripts/mix/n.py": SITE}, base)
    (finding,) = _locks(_run(root))
    assert "scripts/mix" in finding and "gated repository paths" in finding


def test_nonzero_directory_is_not_locked(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/cold/c.py": BULK, "scripts/hot/h.py": SITE + SITE.replace("X", "Y") + BULK})
    assert _locks(_run(root)) == []


def test_new_subdirectory_of_zero_directory_is_locked(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/hot/r.py": None, "scripts/zero/sub/r.py": ROOT + BULK})
    failed = _run(root)
    (finding,) = _locks(failed)
    assert "scripts/zero/sub" in finding and "module-location roots" in finding


def test_new_directory_without_zero_ancestor_is_not_locked(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/cold/c.py": BULK, "scripts/fresh/n.py": SITE + BULK})
    assert _locks(_run(root)) == []


def test_exempt_module_is_skipped(tmp_path: Path) -> None:
    root = _repo(tmp_path, {f"{PKG}/roots.py": ROOT, f"{PKG}/other.py": "x = 2\n"})
    assert _locks(_run(root)) == []


def test_exempt_module_counts_for_gated_lock(tmp_path: Path) -> None:
    root = _repo(tmp_path, {f"{PKG}/roots.py": SITE, f"{PKG}/other.py": "x = 2\n"})
    (finding,) = _locks(_run(root))
    assert PKG in finding and "gated repository paths" in finding and f"{PKG}/roots.py:1" in finding


def test_unparseable_module_drops_from_totals(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/zero/z.py": "def broken(:\n" + SITE})
    assert _locks(_run(root)) == []


def test_deleting_last_module_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/gone/g.py": None})
    assert _locks(_run(root)) == []


def test_subdirectory_is_its_own_directory(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/hot/h.py": BULK, "scripts/hot/sub/s.py": SITE})
    (finding,) = _locks(_run(root))
    assert "scripts/hot/sub" in finding and "scripts/hot/h.py" not in finding


def test_no_base_skips_the_lock(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/hot/h.py": BULK, "scripts/zero/z.py": SITE})
    _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    assert _locks(_run(root)) == []


def test_base_read_failure_is_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {"scripts/zero/z.py": "x = 2\n"})
    real = lock._git

    def failing(cwd: Path, *args: str):  # type: ignore[no-untyped-def]
        if args[0] == "ls-tree":
            return subprocess.CompletedProcess(args, 128, b"", b"boom")
        return real(cwd, *args)

    monkeypatch.setattr(lock, "_git", failing)
    (finding,) = _locks(_run(root))
    assert "ls-tree" in finding and "boom" in finding


def test_base_blob_read_failure_is_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {"scripts/hot/h.py": BULK, "scripts/zero/z.py": SITE})
    real = lock._git

    def failing(cwd: Path, *args: str):  # type: ignore[no-untyped-def]
        if args[0] == "show":
            return subprocess.CompletedProcess(args, 128, b"", b"nope")
        return real(cwd, *args)

    monkeypatch.setattr(lock, "_git", failing)
    findings = _locks(_run(root))
    assert findings and all("git show" in f and "nope" in f for f in findings)


@pytest.mark.parametrize(
    ("cause", "said", "then"),
    [
        ("classification", "expected ',' or ']'", "scripts/zero held no module-location roots"),
        ("ls-tree", "boom", "zero lock: git ls-tree"),
    ],
)
def test_a_gated_count_that_cannot_be_made_is_a_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cause: str, said: str, then: str
) -> None:
    moved = {"scripts/hot/r.py": None, "scripts/zero/r.py": ROOT + BULK}
    root = _repo(tmp_path, {**moved, **({CLS_PATH: "directories: [unclosed\n"} if cause == "classification" else {})})
    real = lock._common.run

    def failing(cmd: list[str], **kwargs: object):  # type: ignore[no-untyped-def]
        if cmd[1] == "ls-tree" and cause == "ls-tree":
            return subprocess.CompletedProcess(cmd, 128, b"", b"boom")
        return real(cmd, **kwargs)

    monkeypatch.setattr(lock._common, "run", failing)
    unheld, next_one = _locks(_run(root))
    assert "cannot be counted" in unheld and said in unheld and then in next_one


def test_a_file_that_cannot_be_read_is_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {"scripts/zero/new.py": SITE, "scripts/hot/h.py": BULK}, {"scripts/zero/y.py": "x = 1\n"})
    real = Path.read_text

    def refused(self: Path, *args: str, **kwargs: str) -> str:
        if self.name == "y.py":
            raise PermissionError(13, "refused", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refused)
    unread, _again, held = _locks(_run(root))
    assert "cannot read scripts/zero/y.py" in unread and "scripts/zero/new.py:1" in held


def test_a_base_file_the_tree_lacks_is_read_from_git(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/hot/h.py": BULK, "scripts/zero/z.py": SITE}, {"scripts/zero/far.py": SITE})
    _git(root, "update-index", "--skip-worktree", "scripts/zero/far.py")
    (root / "scripts/zero/far.py").unlink()
    assert _locks(_run(root)) == []


def test_every_helper_states_its_types() -> None:
    source = Path(lock.__file__).read_text(encoding="utf-8")
    functions = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)]
    untyped = [
        f"{f.name}:{a.arg}"
        for f in functions
        for a in (*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs, f.args.vararg, f.args.kwarg)
        if a is not None and a.annotation is None and a.arg != "self"
    ]
    assert functions and not untyped and all(f.returns is not None for f in functions)
    assert "type: ignore" not in source


def test_directories_are_listed_once_however_many_are_selected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    changed = {f"scripts/{d}/{f}.py": "x = 2\n" for d, f in (("zero", "z"), ("gone", "g"), ("paths", "other"))}
    root = _repo(tmp_path, changed)
    base = lock._common.status_diff_base(root)
    real, placed = lock._dir, Counter[str]()

    def counted(rel: str) -> str:
        placed[rel] += 1
        return real(rel)

    monkeypatch.setattr(lock, "_dir", counted)
    failed: list[str] = []
    pairs = [(rel, rel) for rel in changed]
    lock.check_zero_dirs(
        root, base, pairs, failed, roots_of=lambda _t: [], gated_of=lambda _m, _t, _s: [], trees=host.TREES, exempt=()
    )
    assert failed == [] and placed["scripts/cold/c.py"] == 2


def test_an_unchanged_module_that_does_not_parse_leaves_its_directory_locked(tmp_path: Path) -> None:
    base: dict[str, str | None] = {"scripts/zero/broken.py": "def broken(:\n"}
    root = _repo(tmp_path, {"scripts/hot/h.py": BULK, "scripts/zero/z.py": SITE}, base)
    (finding,) = _run(root)
    assert finding.startswith("zero lock: scripts/zero held no gated") and "scripts/zero/z.py:1" in finding


def test_lock_is_classified_repository_only() -> None:
    table = release_table.load(_REPO / CLS_PATH)
    row = table.resolve("scripts/checks/hygiene/_zero_lock.py")
    assert row is not None and row.bucket == "repository_only"


def _parses(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    seen: Counter[str] = Counter()
    real = ast.parse

    def parse(source: str, *args: object, **kwargs: object) -> ast.AST:
        seen[source] += 1
        return real(source, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(ast, "parse", parse)
    return seen


def test_an_unchanged_module_is_parsed_once_per_counter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    same = f"SAME = {str(tmp_path)!r}\n"
    root = _repo(tmp_path, {"scripts/zero/z.py": "x = 2\n"}, base={"scripts/zero/same.py": same})
    seen = _parses(monkeypatch)
    assert _run(root) == []
    assert 1 <= seen[same] <= 2


def test_a_directory_past_zero_on_both_counts_is_not_parsed_further(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    later = f"LATER = {str(tmp_path)!r}\n"
    base = {"scripts/hot/z.py": later, "scripts/hot/zz.py": "x = 1\n"}
    root = _repo(tmp_path, {"scripts/hot/h.py": SITE + BULK + "y = 1\n"}, base=base)
    seen = _parses(monkeypatch)
    real = Path.read_text

    def refused(self: Path, *args: str, **kwargs: str) -> str:
        if self.name == "zz.py":
            raise PermissionError(13, "refused", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refused)
    failed = _run(root)
    assert failed and all("cannot read scripts/hot/zz.py" in f for f in failed)
    assert seen[later] == 0
