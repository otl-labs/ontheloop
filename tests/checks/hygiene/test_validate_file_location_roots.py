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
    root = _repo(tmp_path, {"README.md": "x"}, {"packages/ontheloop-py/src/ontheloop/paths/roots.py": TWO_ROOTS})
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
    assert "ontheloop.paths" in by_path[SRC] and "keep the root in the module" in by_path[SRC]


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
            named = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            label = named.get("name")
            if isinstance(label, ast.Constant) and label.value == name:
                return {key: ast.literal_eval(value) for key, value in named.items()}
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


patch_sites = mod.patch_sites
# scripts.validate is built at run time: a whole-string module path is a dependency-graph edge, which would select this
# test for every change below scripts.validate.
_COMMON_ROOT = "scripts.checks._common.ROOT"
_COMMON_RUN = "scripts.checks._common.run"
_VALIDATE_ROOT = ".".join(("scripts", "validate", "ROOT"))
_PLAN_OBLIGATIONS_ROOT = "scripts.roadmap.plan_obligations.ROOT"
TEST_A = "tests/test_a.py"
TEST_B = "tests/test_b.py"
RESOLVER_TEST = "tests/checks/_common/test_project_resolver.py"
PATCH = 'from unittest.mock import patch\n\ndef test_x():\n    with patch("{}", tmp):\n        pass\n'


def _patch_text(target: str) -> str:
    return PATCH.format(target)


@pytest.mark.parametrize(
    "target",
    [
        _COMMON_ROOT,
        "scripts.checks.hygiene.validate_x._common.ROOT",
        _VALIDATE_ROOT,
        _PLAN_OBLIGATIONS_ROOT,
    ],
)
def test_patch_site_shapes(target: str) -> None:
    assert len(patch_sites(_patch_text(target)) or []) == 1


def test_new_root_patch_site_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {TEST_A: "x = 1\n"}, {TEST_A: _patch_text(_COMMON_ROOT)})
    failed = _run(root)
    assert (
        len(failed) == 1
        and "rose from 0 to 1" in failed[0]
        and "fixture_project" in failed[0]
        and "OTL_PROJECT_ROOT" in failed[0]
    )
    decl = mod.registry.pop_declaration()
    assert decl is not None and decl.count == 1


def test_unchanged_or_lower_total_passes(tmp_path: Path) -> None:
    text = _patch_text(_COMMON_ROOT)
    assert _run(_repo(tmp_path, {TEST_A: text}, {TEST_A: text + "# t\n"})) == []


def test_lower_total_passes(tmp_path: Path) -> None:
    text = _patch_text(_COMMON_ROOT)
    assert _run(_repo(tmp_path, {TEST_A: text}, {TEST_A: "x = 1\n"})) == []


def test_non_resolver_target_not_counted() -> None:
    for target in (
        "scripts.preflight._common.ROOT",
        "scripts.session.postflight._common.ROOT",
        "scripts.ops_portal._common.ROOT",
        _COMMON_RUN,
    ):
        assert patch_sites(_patch_text(target)) == [], target


def test_name_constant_target_counted() -> None:
    text = 'from m import patch\n\nT = "scripts.checks._common.ROOT"\n\ndef test_x():\n    patch(T, 1)\n    patch(T, 2)\n'
    assert patch_sites(text) == [6, 7]
    rebound = text + 'T = "other"\n'
    assert patch_sites(rebound) == []
    shadowed = 'T = "scripts.checks._common.ROOT"\n\ndef test_x(T):\n    patch(T, 1)\n'
    assert patch_sites(shadowed) == []
    imported = "from m import T\n\ndef test_x():\n    patch(T, 1)\n"
    assert patch_sites(imported) == []


def test_fstring_target_counted() -> None:
    ok = '_MODULE = "scripts.checks.hygiene.v"\n\ndef test_x():\n    patch(f"{_MODULE}._common.ROOT", 1)\n'
    assert patch_sites(ok) == [4]
    for bad in (
        'f"{_MODULE!r}._common.ROOT"',
        'f"{_MODULE:>5}._common.ROOT"',
        'f"{other()}._common.ROOT"',
        'f"{unknown}._common.ROOT"',
    ):
        text = f'_MODULE = "scripts.checks.hygiene.v"\n\ndef test_x():\n    patch({bad}, 1)\n'
        assert patch_sites(text) == [], bad


def test_receiver_forms_not_counted() -> None:
    forms = [
        'patch.object(_common, "ROOT", 1)',
        'monkeypatch.setattr(_common, "ROOT", 1)',
        'setattr(_common, "ROOT", 1)',
        'monkeypatch.setattr(module, "scripts.checks._common.ROOT", 1)',
        "_common.ROOT = 1",
        'patch.multiple("scripts.checks._common", ROOT=1)',
        'patch.dict("scripts.checks._common.ROOT", {})',
        'patch("scripts.checks." + "_common.ROOT", 1)',
        'patch("scripts.checks.{}._common.ROOT".format("x"), 1)',
        'sys.modules["scripts.checks._common"].ROOT',
    ]
    for form in forms:
        assert patch_sites(f"def test_x():\n    {form}\n") == [], form
    assert patch_sites(f"monkeypatch.setattr({_VALIDATE_ROOT!r}, 1)\n") == [1]


def test_binding_forms_and_target_keyword() -> None:
    text = (
        "from m import patch\n"
        'T: str = "scripts.checks._common.ROOT"\n'
        "try:\n    pass\nexcept ValueError as err:\n    pass\n"
        "def test_x():\n    patch(target=T)\n"
    )
    assert patch_sites(text) == [8]
    assert patch_sites("def test_x():\n    patch()\n") == []


def test_untracked_tests_listing_failure_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT}, {SRC: ONE_ROOT + "# t\n"})
    real = mod._git

    def fake(r: Path, *args: str) -> subprocess.CompletedProcess:
        if args[0] == "ls-files" and mod.TEST_GLOB in args:
            return subprocess.CompletedProcess(args, 1, b"", b"boom")
        return real(r, *args)

    monkeypatch.setattr(mod, "_git", fake)
    failed = _run(root)
    decl = mod.registry.pop_declaration()
    assert len(failed) == 1 and "untracked tests/ listing" in failed[0] and decl is not None and decl.count == 0


def test_unparseable_file_counts_zero(tmp_path: Path) -> None:
    assert patch_sites("def (:\n") is None
    root = _repo(tmp_path, {TEST_A: _patch_text(_VALIDATE_ROOT)}, {TEST_A: "def (:\n"})
    assert _run(root) == []


def test_untracked_test_file_joins_the_totals(tmp_path: Path) -> None:
    root = _repo(tmp_path, {TEST_A: "x = 1\n"}, {TEST_B: _patch_text(_VALIDATE_ROOT)}, commit_branch=False)
    failed = _run(root)
    assert len(failed) == 1 and "rose from 0 to 1" in failed[0]


def test_moved_sites_net_out(tmp_path: Path) -> None:
    text = _patch_text(_VALIDATE_ROOT)
    assert _run(_repo(tmp_path, {TEST_A: text}, {TEST_A: None, TEST_B: text})) == []


def test_split_nets_out(tmp_path: Path) -> None:
    one = _patch_text(_VALIDATE_ROOT)
    two = one + one.split("\n\n", 1)[1]
    assert _run(_repo(tmp_path, {TEST_A: two}, {TEST_A: one, TEST_B: one})) == []


def test_resolver_contract_file_exempt(tmp_path: Path) -> None:
    root = _repo(tmp_path, {RESOLVER_TEST: "x = 1\n"}, {RESOLVER_TEST: _patch_text(_COMMON_ROOT)})
    assert _run(root) == []


def test_fixture_project_use_does_not_count(tmp_path: Path) -> None:
    text = "def test_x(fixture_project):\n    assert fixture_project\n"
    assert _run(_repo(tmp_path, {TEST_A: "x = 1\n"}, {TEST_A: text})) == []


def test_tests_diff_failure_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {SRC: ONE_ROOT}, {SRC: ONE_ROOT + "# t\n"})
    real = mod._git

    def fake(r: Path, *args: str) -> subprocess.CompletedProcess:
        if args[0] == "diff" and mod.TEST_GLOB in args:
            return subprocess.CompletedProcess(args, 1, b"", b"boom")
        return real(r, *args)

    monkeypatch.setattr(mod, "_git", fake)
    failed = _run(root)
    decl = mod.registry.pop_declaration()
    assert len(failed) == 1 and "tests/" in failed[0] and decl is not None and decl.count == 0


def test_entry_globs_match_tests_path() -> None:
    globs = _entry_kwargs("validate_file_location_roots")["pre_globs"]
    assert isinstance(globs, tuple)
    assert any(fnmatch.fnmatch("tests/checks/hygiene/test_x.py", g) for g in globs)


def test_an_unreadable_module_stops_the_check_with_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {"README.md": "x"}, {SRC: "x = 1\n"})

    def refused(self: Path) -> bytes:
        raise PermissionError(13, "refused", str(self))

    monkeypatch.setattr(Path, "read_bytes", refused)
    (finding,) = _run(root)
    assert finding.startswith("file-location roots: the check stopped") and SRC in finding


def test_a_gated_count_that_cannot_be_made_leaves_the_root_half_of_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = {"scripts/a/r.py": TWO_ROOTS, "scripts/b/z.py": "x = 1\n"}
    root = _repo(tmp_path, base, {"scripts/a/r.py": None, "scripts/b/r.py": TWO_ROOTS})

    def unmade(_root: Path, _base: str) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(mod._repo_paths, "gated_counter", unmade)
    unheld, held = _run(root)
    assert unheld.startswith("zero lock: gated repository paths cannot be counted") and unheld.endswith("boom")
    assert "scripts/b held no module-location roots" in held


def test_the_docstring_names_the_stopped_check() -> None:
    text = " ".join((mod.__doc__ or "").split())
    assert "stops the check with one finding that names the file" in text
    assert "at the base it is not compared, so a repair of a broken module stays mergeable" in text


def test_a_new_use_of_a_moved_name_fails_and_an_old_one_stays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gone = mod._moved_imports.Move("scripts/gone", "ontheloop.gone", "2030-01-01", "test_gone_alias.py")
    monkeypatch.setattr(mod._moved_imports, "MOVES", (gone,))
    old = "from scripts.gone import a\n"
    base = {"scripts/kept.py": old, "scripts/more.py": old}
    head = {"scripts/kept.py": old + "x = 1\n", "scripts/more.py": old + "import scripts.gone\n", "tests/test_new.py": old}
    findings = [f.split(":")[0] for f in _run(_repo(tmp_path, base, head)) if "a moved module's old name rose" in f]
    assert sorted(findings) == ["scripts/more.py", "tests/test_new.py"]
