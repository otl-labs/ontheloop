"""Mirror test for validate_file_location_roots (rec-5824): synthetic two-commit repos under tmp_path."""

from __future__ import annotations

import ast
import fnmatch
import importlib
import subprocess
from pathlib import Path

import pytest

MANIFEST = Path(__file__).resolve().parents[3] / "scripts" / "checks" / "hygiene" / "_manifest.py"
mod = importlib.import_module("scripts.checks.hygiene.validate_file_location_roots")
root_sites = mod.root_sites
SRC = "scripts/mod_x.py"
HEAD = "from pathlib import Path\n"
ONE_ROOT = HEAD + "ROOT = Path(__file__).resolve().parents[1]\n"
TWO_ROOTS = ONE_ROOT + "OTHER = Path(__file__).parent.parent\n"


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


def _repo(tmp_path: Path, base: dict[str, str | None], branch: dict[str, str | None], commit_branch: bool = True) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(root, "config", key, value)
    _write(root, base)
    _commit(root, "base")
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "push", "-q", "origin", "main")
    _git(root, "fetch", "-q", "origin")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, branch)
    if commit_branch:
        _commit(root, "branch")
    return root


def _run(root: Path) -> list[str]:
    failed: list[str] = []
    mod.registry.pop_declaration()
    mod.validate_file_location_roots(failed, root=root)
    return failed


@pytest.fixture(autouse=True)
def _no_push_context(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)


def test_planted_file_location_root_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"README.md": "x"}, {SRC: ONE_ROOT, "scripts/depth.py": ONE_ROOT, ".claude/hooks/h.py": ONE_ROOT})
    failed = _run(root)
    decl = mod.registry.pop_declaration()
    assert failed
    assert len(failed) == 3 and any(".claude/hooks/h.py" in f for f in failed)
    assert decl is not None and decl.kind == "examined" and decl.count == 3


def test_rise_in_existing_file_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT}, {SRC: TWO_ROOTS})
    failed = _run(root)
    assert len(failed) == 1 and "from 1 to 2" in failed[0]
    equal = tmp_path / "eq"
    equal.mkdir()
    ok_root = _repo(equal, {SRC: TWO_ROOTS}, {SRC: ONE_ROOT})
    assert _run(ok_root) == []
    same = tmp_path / "same"
    same.mkdir()
    assert _run(_repo(same, {SRC: ONE_ROOT}, {SRC: ONE_ROOT + "# touched\n"})) == []


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("from pathlib import Path\nR = Path(__file__).parent.parent\n", 1),
        ("from pathlib import Path\nR = Path(__file__).resolve().parents[1]\n", 1),
        ("import os\nR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n", 1),
        ("import os\nR = os.path.join(os.path.dirname(__file__), '..')\n", 1),
        ("from pathlib import Path\nR = Path(__file__).parent / '..'\n", 1),
        ("from pathlib import Path\nHERE = Path(__file__).resolve().parent\nR = HERE.parent\n", 1),
        ("from pathlib import Path\nA = Path(__file__).parent.parent; B = Path(__file__).parents[2]\n", 2),
    ],
)
def test_counted_shapes(text: str, count: int) -> None:
    assert len(root_sites(text)[0]) == count


@pytest.mark.parametrize(
    "text",
    [
        "from pathlib import Path\nD = Path(__file__).parent / 'data.yaml'\n",
        "import os\nD = os.path.join(os.path.dirname(__file__), 'data.yaml')\n",
        "from pathlib import Path\nD = Path(__file__) / '..'\n",
        "import os\nD = os.environ['CLAUDE_PROJECT_DIR']\n",
        "from importlib.resources import files\nD = files(__package__)\n",
    ],
)
def test_uncounted_shapes(text: str) -> None:
    assert root_sites(text)[0] == []


def test_one_sibling_read_is_a_sibling_not_a_root() -> None:
    roots, siblings = root_sites("from pathlib import Path\nD = Path(__file__).parent / 'data.yaml'\n")
    assert roots == [] and siblings == [2]


def test_test_file_and_deleted_file_do_not_count(tmp_path: Path) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT, "x.txt": "a"}, {SRC: None, "tests/test_a.py": ONE_ROOT})
    failed = _run(root)
    assert failed == []


def test_resolver_module_is_exempt(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"README.md": "x"}, {"scripts/paths/roots.py": TWO_ROOTS})
    assert _run(root) == []


def test_rename_keeps_base_count(tmp_path: Path) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT + "# pad\n" * 30}, {SRC: None, "scripts/mod_y.py": ONE_ROOT + "# pad\n" * 30})
    assert _run(root) == []


def test_fix_text_names_remedy_per_tree(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"README.md": "x"}, {".claude/hooks/h.py": ONE_ROOT, "src/m.py": ONE_ROOT, SRC: ONE_ROOT})
    failed = _run(root)
    by_path = {f.split(":")[0]: f for f in failed}
    assert "CLAUDE_PROJECT_DIR" in by_path[".claude/hooks/h.py"]
    assert "importlib.resources" in by_path["src/m.py"]
    assert "scripts.paths" in by_path[SRC] and "keep the root in the module" in by_path[SRC]


def test_push_context_base_is_used_when_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT}, {SRC: TWO_ROOTS})
    calls: list[Path | None] = []

    def fake(r: Path | None = None) -> str:
        calls.append(r)
        return "HEAD"

    monkeypatch.setattr(mod._common, "status_diff_base", fake)
    failed = _run(root)
    assert calls == [root] and failed == []


def test_base_runtime_error_is_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(root: Path | None = None) -> str:
        raise RuntimeError("no base")

    monkeypatch.setattr(mod._common, "status_diff_base", boom)
    failed = _run(_repo(tmp_path, {"a": "x"}, {"b": "y"}))
    decl = mod.registry.pop_declaration()
    assert len(failed) == 1 and "no usable base" in failed[0]
    assert decl is not None and decl.kind == "examined" and decl.count == 0


def test_no_base_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod._common, "status_diff_base", lambda root=None: None)
    failed = _run(_repo(tmp_path, {"a": "x"}, {"b": "y"}))
    decl = mod.registry.pop_declaration()
    assert failed == [] and decl is not None and decl.kind == "skipped"


def test_unparsable_head_file_fails(tmp_path: Path) -> None:
    failed = _run(_repo(tmp_path, {"a": "x"}, {SRC: "def (:\n"}))
    assert len(failed) == 1 and "does not parse" in failed[0]


def test_unparsable_base_blob_is_not_compared(tmp_path: Path) -> None:
    failed = _run(_repo(tmp_path, {SRC: "def (:\n"}, {SRC: TWO_ROOTS}))
    assert failed == []


def test_unreadable_base_blob_counts_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT}, {SRC: ONE_ROOT + "# touched\n"})
    real = mod._git

    def fake(r: Path, *args: str) -> subprocess.CompletedProcess:
        if args[0] == "show":
            return subprocess.CompletedProcess(args, 128, b"", b"bad object")
        return real(r, *args)

    monkeypatch.setattr(mod, "_git", fake)
    failed = _run(root)
    assert len(failed) == 1 and "from 0 to 1" in failed[0]


def test_git_failures_are_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT}, {SRC: ONE_ROOT + "# t\n"})
    real = mod._git

    def fake_diff(r: Path, *args: str) -> subprocess.CompletedProcess:
        if args[0] == "diff":
            return subprocess.CompletedProcess(args, 1, b"", b"boom")
        return real(r, *args)

    monkeypatch.setattr(mod, "_git", fake_diff)
    failed = _run(root)
    decl = mod.registry.pop_declaration()
    assert len(failed) == 1 and "git diff" in failed[0] and decl is not None and decl.count == 0

    def fake_ls(r: Path, *args: str) -> subprocess.CompletedProcess:
        if args[0] == "ls-files":
            return subprocess.CompletedProcess(args, 1, b"", b"boom")
        return real(r, *args)

    monkeypatch.setattr(mod, "_git", fake_ls)
    failed = _run(root)
    decl = mod.registry.pop_declaration()
    assert len(failed) == 1 and "untracked listing" in failed[0] and decl is not None and decl.count == 0


def _entry_kwargs(name: str) -> dict[str, object]:
    tree = ast.parse(MANIFEST.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Entry":
            kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords if kw.arg}
            if kwargs.get("name") == name:
                return kwargs
    raise AssertionError(f"no Entry named {name}")


def test_entry_globs_match_depth_one_paths() -> None:
    entry = _entry_kwargs("validate_file_location_roots")
    assert entry["pre"] is True
    globs = entry["pre_globs"]
    assert isinstance(globs, tuple)
    for path in (".claude/hooks/merge_gate.py", "scripts/build_lambda.py", "src/common/x.py"):
        assert any(fnmatch.fnmatch(path, g) for g in globs), path


def test_census_prints_per_package_totals(capsys: pytest.CaptureFixture[str]) -> None:
    assert mod.main(["--census"]) == 0
    out = capsys.readouterr().out
    assert "TOTAL: roots=" in out and "scripts/checks:" in out


def test_registered_check_runs_clean_on_a_branch_without_changes(tmp_path: Path) -> None:
    failed = _run(_repo(tmp_path, {"a": "x"}, {"a": "x"}))
    decl = mod.registry.pop_declaration()
    assert failed == [] and decl is not None and decl.kind == "examined" and decl.count == 0


def test_package_grouping_and_unparsable_census_file(tmp_path: Path) -> None:
    assert mod._package("scripts/top.py") == "scripts"
    assert mod._package("scripts/checks/hygiene/x.py") == "scripts/checks"
    assert mod._package("README.md") == "README.md"
    root = _repo(tmp_path, {"scripts/bad.py": "def (:\n", "scripts/ok/x.py": ONE_ROOT}, {})
    table = mod.census(root)
    assert table == {"scripts/ok": (1, 0)}


def test_main_exit_code_follows_failures(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(mod, "validate_file_location_roots", lambda failed, root=None: failed.append("boom"))
    assert mod.main([]) == 1
    assert "boom" in capsys.readouterr().out
    monkeypatch.setattr(mod, "validate_file_location_roots", lambda failed, root=None: None)
    assert mod.main([]) == 0
