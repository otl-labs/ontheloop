"""Mirror test for _repo_paths (rec-5573): synthetic two-commit repos under tmp_path."""

from __future__ import annotations

import ast
import fnmatch
import importlib
import subprocess
from pathlib import Path

import pytest

from scripts.checks.contracts import release_table

rp = importlib.import_module("scripts.checks.hygiene._repo_paths")
host = importlib.import_module("scripts.checks.hygiene.validate_file_location_roots")
_REPO = Path(__file__).resolve().parents[3]
CLS_PATH = "docs/contracts/release-classification.yaml"
SA_PATH = "docs/contracts/structural-assumptions.yaml"
CLS = """directories:
  scripts/: core_engine
  docs/: repository_only
  config/: release_schema_defaults
  packages/ontheloop-py/src/ontheloop/: core_engine
files:
  scripts/ro.py: repository_only
  scripts/split_code.py: {split: [core_engine, repository_only], rec: rec-1}
  docs/split_all.md: {split: [release_schema_defaults, repository_only], rec: rec-1}
  docs/split_prof.md: {split: [release_schema_defaults, optional_profile, repository_only], rec: rec-1}
  docs/contracts/s.yaml: {split: [optional_profile, repository_only], rec: rec-1}
  docs/contracts/foo.yaml: repository_only
  docs/contracts/ships.yaml: release_schema_defaults
  docs/contracts/personas/t.txt: repository_only
  config/core.yaml: core_engine
exact_only: [docs/contracts/]
"""
NO_ROWS = "structural_assumptions: []\n"
TRACKED = {
    "README.md": "x\n",
    ".gitignore": "x\n",
    "AGENTS.md": "x\n",
    ".claude/settings.json": "{}\n",
    "docs/DECISIONS.md": "x\n",
    "docs/a.md": "x\n",
    "docs/old.md": "x\n",
    "docs/new.md": "x\n",
    "docs/tool.py": "x = 1\n",
    "docs/split_all.md": "x\n",
    "docs/split_prof.md": "x\n",
    "docs/contracts/foo.yaml": "x: 1\n",
    "docs/contracts/s.yaml": "x: 1\n",
    "docs/contracts/ships.yaml": "x: 1\n",
    "docs/contracts/personas/t.txt": "x\n",
    "config/defaults.yaml": "x: 1\n",
    "config/core.yaml": "x: 1\n",
    "scripts/engine.py": "x = 1\n",
    "scripts/ro.py": "x = 1\n",
    "scripts/split_code.py": "x = 1\n",
    "scripts/checks/c.py": "x = 1\n",
    "scripts/llm_x.py": "x = 1\n",
    "scripts/personas/x.py": "x = 1\n",
    "scripts/llm/y.py": "x = 1\n",
    "packages/ontheloop-py/src/ontheloop/pkg.py": "x = 1\n",
    CLS_PATH: CLS,
    SA_PATH: NO_ROWS,
}
TABLE = release_table.loads(CLS)


def _sites(text: str) -> list:
    found = rp.path_sites(text, list(TRACKED), TABLE)
    assert found is not None
    return found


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


def _repo(tmp_path: Path, base: dict[str, str | None], branch: dict[str, str | None], plain: bool = False) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(root, "config", key, value)
    start = {k: v for k, v in TRACKED.items() if not (plain and k in (CLS_PATH, SA_PATH))}
    _write(root, {**start, **base})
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


def _mine(failed: list[str]) -> list[str]:
    return [f for f in failed if f.startswith("repository paths:")]


def _row(location: str, paths: list[str], rid: str = "SA-90") -> str:
    entries = ", ".join(f'"{p}"' for p in paths)
    return (
        "structural_assumptions:\n"
        f'  - {{id: {rid}, assumption: "x", location: {location}, status: open, owning_item: "T4.24:c9", '
        f"paths: [{entries}]}}\n"
    )


@pytest.fixture(autouse=True)
def _no_push_context(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)


def test_planted_quoted_contract_path_in_core_module_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {"scripts/core.py": 'X = "docs/contracts/foo.yaml"\n'})
    joined = "\n".join(_run(root))
    assert "scripts/core.py:1 docs/contracts/foo.yaml" in joined and "ontheloop.paths.role" in joined


def test_a_read_of_a_contract_by_name_is_counted(tmp_path: Path) -> None:
    read = "N = 'foo.yaml'\nX = contract(N)\n"
    grown = _mine(_run(_repo(tmp_path / "new", {}, {"scripts/core.py": read})))
    assert len(grown) == 1 and "from 0 to 1 (scripts/core.py:1 docs/contracts/foo.yaml (repository_only))" in grown[0]
    assert "reads by name of a contract that does not ship" in grown[0]
    by_path = {"scripts/core.py": 'X = "docs/contracts/foo.yaml"\n'}
    assert _mine(_run(_repo(tmp_path / "same", by_path, {"scripts/core.py": read}))) == []
    assert _mine(_run(_repo(tmp_path / "ships", {}, {"scripts/core.py": 'X = contract_schema("ships.yaml")\n'}))) == []


def test_a_read_by_name_leaves_the_zero_lock_on_paths_as_it_is(tmp_path: Path) -> None:
    held = {"scripts/checks/held.py": "X = contract('foo.yaml')\n"}
    root = _repo(tmp_path, held, {"scripts/checks/held.py": 'X = "docs/contracts/foo.yaml"\n'})
    assert any(f.startswith("zero lock:") for f in _run(root))


@pytest.mark.parametrize(
    ("text", "literal", "counted"),
    [
        ('X = contract("foo.yaml")\n', "foo.yaml", True),
        ('X = contract_rel("personas/t.txt")\n', "personas/t.txt", True),
        ('X = contracts_dir() / "personas" / "t.txt"\n', "personas/t.txt", True),
        ('X = contract("ships.yaml")\n', "ships.yaml", False),
        ('X = contract("s.yaml")\n', "s.yaml", False),
    ],
)
def test_a_contract_name_counts_unless_the_contract_ships(text: str, literal: str, counted: bool) -> None:
    (site,) = _sites(text)
    assert (site.literal, site.gated) == (f"docs/contracts/{literal}", False)
    assert rp._counted("scripts/core.py", [site], []) == ([site] if counted else [])


def test_a_name_that_is_no_contract_or_only_told_is_not_counted() -> None:
    assert _sites('X = contract("gone.yaml")\nprint("foo.yaml")\nY = "see foo.yaml"\n') == []
    assert _sites('N = "foo"\nX = contract(f"{N}.yaml")\n') == []
    (site,) = _sites('E = Entry(pre_globs=("foo.yaml",))\n')
    assert rp._counted("scripts/core.py", [site], []) == []


def test_join_chain_counts_once() -> None:
    assert [s.literal for s in _sites('Y = os.path.join("docs", "a.md")\n')] == ["docs/a.md"]
    assert [s.literal for s in _sites('X = ROOT / "docs" / "DECISIONS.md"\n')] == ["docs/DECISIONS.md"]


def test_join_chain_stops_at_first_non_constant() -> None:
    assert [s.literal for s in _sites('X = ROOT / "docs" / name / "x.yaml"\n')] == ["docs"]


def test_message_docstring_and_fstring_do_not_count() -> None:
    text = (
        '"""docs/DECISIONS.md"""\n'
        "def f(x):\n"
        '    """docs/a.md"""\n'
        '    msg = f"docs/DECISIONS.md {x}"\n'
        '    print("docs/DECISIONS.md")\n'
        '    log.warning("docs/a.md")\n'
        '    assert x, "docs/a.md"\n'
        '    raise ValueError("docs/DECISIONS.md")\n'
    )
    assert _sites(text) == []


def test_sink_call_keyword_argument_path_is_counted() -> None:
    text = (
        'log.error(msg, path=Path("docs") / "a.md")\nprint(x, file=open("docs/old.md"))\n'
        'log.info("docs/a.md", Path("docs") / "a.md")\n'
    )
    assert [(s.line, s.literal, s.gated) for s in _sites(text)] == [(1, "docs/a.md", True), (2, "docs/old.md", True)]


@pytest.mark.parametrize(
    ("bound", "call"),
    [
        ("from pathlib import Path as P", 'P("docs", "a.md")'),
        ("from pathlib import PurePath as P", 'P("docs") / "a.md"'),
        ("import pathlib", 'pathlib.Path("docs", "a.md")'),
        ("import pathlib as pl", 'pl.PurePath("docs", "a.md")'),
        ("import os.path as osp", 'osp.join("docs", "a.md")'),
        ("import os as o", 'o.path.join("docs", "a.md")'),
        ("from os import path", 'path.join("docs", "a.md")'),
        ("from os.path import join as j", 'j("docs", "a.md")'),
    ],
)
def test_a_join_counts_however_its_name_is_imported(bound: str, call: str) -> None:
    assert [s.literal for s in _sites(f"{bound}\nX = {call}\n")] == ["docs/a.md"]


def test_a_name_that_only_looks_like_a_path_join_is_not_one() -> None:
    assert _sites('from .local import P\nfrom shop import Path as Q\nX = P("docs", "a.md")\nY = Q("docs", "a.md")\n') == []
    assert [s.literal for s in _sites('from shop import Path\nX = Path("docs", "a.md")\n')] == ["docs/a.md"]


def test_glob_and_pre_globs_are_reported_not_gated() -> None:
    sites = _sites('G = "docs/*.md"\nE = Entry(pre_globs=("docs/DECISIONS.md", "scripts/*.py"))\n')
    assert {(s.form, s.literal) for s in sites} == {
        ("glob", "docs/*.md"),
        ("manifest", "docs/DECISIONS.md"),
        ("manifest", "scripts/*.py"),
    }
    assert not any(s.gated for s in sites)


def test_core_engine_code_target_is_reported_not_gated() -> None:
    (site,) = _sites('X = "scripts/engine.py"\n')
    assert site.bucket == "core_engine" and not site.gated


def test_code_directory_join_is_reported() -> None:
    (site,) = _sites('X = ROOT / "scripts" / "checks" / name\n')
    assert site.literal == "scripts/checks" and not site.gated


def test_release_default_target_is_gated() -> None:
    (site,) = _sites('X = "config/defaults.yaml"\n')
    assert site.bucket == "release_schema_defaults" and site.gated


def test_repository_only_py_target_is_gated() -> None:
    (site,) = _sites('X = "docs/tool.py"\n')
    assert site.gated and site.bucket == "repository_only"


def test_core_engine_content_target_is_gated() -> None:
    (site,) = _sites('X = "config/core.yaml"\n')
    assert site.bucket == "core_engine" and site.gated


def test_split_all_gated_parts_is_gated() -> None:
    (site,) = _sites('X = "docs/split_all.md"\n')
    assert site.bucket == "split" and site.gated


def test_split_with_profile_part_on_content_is_gated() -> None:
    assert _sites('X = "docs/split_prof.md"\n')[0].gated
    assert not _sites('X = "scripts/split_code.py"\n')[0].gated


def test_content_directory_join_is_gated() -> None:
    (site,) = _sites('X = ROOT / "docs" / "contracts" / name\n')
    assert site.literal == "docs/contracts" and site.gated


def test_move_between_modules_nets_out(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {"scripts/a.py": 'X = "docs/a.md"\n'},
        {"scripts/a.py": "X = 1\n", "scripts/b.py": 'X = "docs/a.md"\n'},
    )
    assert _mine(_run(root)) == []


def test_renamed_target_nets_out(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {"scripts/a.py": 'X = "docs/old.md"\n'},
        {"docs/old.md": None, "docs/renamed.md": "x\n", "scripts/a.py": 'X = "docs/renamed.md"\n'},
    )
    assert _mine(_run(root)) == []


def test_repository_only_module_is_not_scanned(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {"scripts/ro.py": 'X = "docs/a.md"\n'})
    assert _mine(_run(root)) == []


def test_reclassification_alone_never_fires(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {"scripts/ro.py": 'X = "docs/a.md"\n'},
        {"scripts/ro.py": 'X = "docs/a.md"\nY = 1\n', CLS_PATH: CLS.replace("  scripts/ro.py: repository_only\n", "")},
    )
    assert _mine(_run(root)) == []


def test_row_paths_excuses_literal_under_location(tmp_path: Path) -> None:
    sa = _row("scripts/", [".gitignore"])
    plain = _repo(tmp_path / "p", {}, {"scripts/m.py": 'X = ".gitignore"\n'})
    excused = _repo(tmp_path / "e", {SA_PATH: sa}, {"scripts/m.py": 'X = ".gitignore"\n'})
    assert _mine(_run(plain))
    assert _mine(_run(excused)) == []


def test_row_paths_does_not_excuse_outside_location(tmp_path: Path) -> None:
    root = _repo(tmp_path, {SA_PATH: _row("scripts/llm", [".gitignore"])}, {"scripts/llm_x.py": 'X = ".gitignore"\n'})
    assert any("rose" in f for f in _mine(_run(root)))


def test_row_location_is_segment_bounded(tmp_path: Path) -> None:
    covered = _repo(
        tmp_path / "c", {SA_PATH: _row("scripts/personas/", [".gitignore"])}, {"scripts/personas/x.py": 'X = ".gitignore"\n'}
    )
    assert _mine(_run(covered)) == []
    leaking = _repo(tmp_path / "l", {SA_PATH: _row("scripts/llm", [".gitignore"])}, {"scripts/llm/y.py": 'X = ".gitignore"\n'})
    assert _mine(_run(leaking)) == []


def test_stale_row_paths_entry_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {SA_PATH: _row("scripts/", ["AGENTS.md"])}, {"scripts/m.py": "X = 1\n"})
    assert any("stale exemption" in f for f in _mine(_run(root)))


def test_row_paths_outside_external_list_fails(tmp_path: Path) -> None:
    bad = _repo(tmp_path / "b", {SA_PATH: _row("scripts/", ["docs/a.md"])}, {"scripts/m.py": 'X = "docs/a.md"\n'})
    assert any("outside the externally dictated" in f for f in _mine(_run(bad)))
    good = _repo(
        tmp_path / "g",
        {SA_PATH: _row("scripts/", [".claude/settings.json"])},
        {"scripts/m.py": 'X = ".claude/settings.json"\n'},
    )
    assert _mine(_run(good)) == []


def test_row_paths_on_non_path_location_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {SA_PATH: _row("dec-12", ["AGENTS.md"])}, {"scripts/m.py": "X = 1\n"})
    assert any("not a repository path" in f for f in _mine(_run(root)))


def test_package_module_must_hold_zero(tmp_path: Path) -> None:
    pkg = "packages/ontheloop-py/src/ontheloop/pkg.py"
    root = _repo(tmp_path, {pkg: 'X = "docs/a.md"\n'}, {"README.md": "y\n"})
    assert any("ontheloop package must hold no gated" in f and pkg in f for f in _run(root))


@pytest.mark.parametrize(("name", "held"), [("foo.yaml", 1), ("ships.yaml", 0)])
def test_the_package_zero_counts_a_contract_read_by_name(tmp_path: Path, name: str, held: int) -> None:
    pkg = "packages/ontheloop-py/src/ontheloop/pkg.py"
    root = _repo(tmp_path, {pkg: f"X = contract({name!r})\n"}, {"README.md": "y\n"})
    found = _mine(_run(root))
    assert len(found) == held and all(f"{pkg}:1 docs/contracts/{name}" in f and "by name" in f for f in found)


def test_package_zero_runs_without_a_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pkg = "packages/ontheloop-py/src/ontheloop/pkg.py"
    root = _repo(tmp_path, {pkg: 'X = "docs/a.md"\n'}, {"README.md": "y\n"})
    monkeypatch.setattr(host._common, "status_diff_base", lambda _root=None: None)
    failed: list[str] = []
    host.registry.pop_declaration()
    host.validate_file_location_roots(failed, root=root)
    decl = host.registry.pop_declaration()
    assert any("ontheloop package must hold no gated" in f for f in failed)
    assert decl is not None and decl.kind == "skipped" and "1 shipping modules" in decl.reason


def test_absent_classification_examines_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {"scripts/m.py": 'X = "docs/a.md"\n'}, plain=True)
    assert _mine(_run(root)) == []
    decl = host.registry.pop_declaration()
    assert decl is not None and decl.count == 1


def test_examined_counts_scanned_modules(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {"scripts/m.py": "X = 1\n"})
    _run(root)
    decl = host.registry.pop_declaration()
    assert decl is not None and decl.count == 3


def test_tracked_but_deleted_module_is_skipped(tmp_path: Path) -> None:
    pkg = "packages/ontheloop-py/src/ontheloop/gone.py"
    root = _repo(tmp_path, {pkg: "X = 1\n", SA_PATH: _row("scripts/", [".gitignore"])}, {"scripts/m.py": 'X = ".gitignore"\n'})
    assert _run(root) == []
    (root / pkg).unlink()
    (root / "scripts/engine.py").unlink()
    assert _run(root) == [] and rp.census_lines(root)[-1] == "repository paths gated=0 excused=1"


def test_an_uncommitted_deletion_counts_as_a_committed_one(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/m.py": 'X = "docs/a.md"\nY = "docs/old.md"\n'}, {"README.md": "y\n"})
    (root / "docs/a.md").unlink()
    before = rp.census(root)
    _commit(root, "deleted")
    assert before == rp.census(root) == {("path", "repository_only"): 1}


def test_a_link_that_leads_nowhere_is_no_module(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/m.py": "X = 1\n"}, {"scripts/m.py": "X = 2\n"})
    (root / "packages/ontheloop-py/src/ontheloop/link.py").symlink_to("nowhere.py")
    failed: list[str] = []
    assert rp.check_repo_paths(root, "origin/main", failed) == 2 and failed == []


def test_a_module_a_sparse_checkout_left_out_is_a_finding(tmp_path: Path) -> None:
    pkg = "packages/ontheloop-py/src/ontheloop/pkg.py"
    root = _repo(tmp_path, {pkg: "X = 1\n"}, {"scripts/m.py": "X = 2\n"})
    _git(root, "update-index", "--skip-worktree", pkg)
    (root / pkg).unlink()
    (finding,) = _run(root)
    assert finding.startswith("file-location roots: the check stopped") and pkg in finding


def test_malformed_classification_is_one_finding(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {CLS_PATH: "directories: [unclosed\n", "scripts/m.py": 'X = "docs/a.md"\n'})
    assert len(_mine(_run(root))) == 1


def test_base_read_failure_is_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {"scripts/m.py": "X = 1\n"}, {"scripts/m.py": "X = 2\n"})
    real = rp._git

    def flaky(cwd: Path, *args: str):  # type: ignore[no-untyped-def]
        return real(cwd, "show", "origin/nowhere:missing") if args[0] == "show" else real(cwd, *args)

    monkeypatch.setattr(rp, "_git", flaky)
    failed: list[str] = []
    rp.check_repo_paths(root, "origin/main", failed)
    assert any("git show" in f for f in failed)


def test_unparseable_side_drops_the_pair(tmp_path: Path) -> None:
    head_broken = _repo(tmp_path / "h", {"scripts/m.py": 'X = "docs/a.md"\n'}, {"scripts/m.py": 'def (:\nX = "docs/a.md"\n'})
    assert _mine(_run(head_broken)) == []
    base_broken = _repo(tmp_path / "b", {"scripts/m.py": "def (:\n"}, {"scripts/m.py": 'X = "docs/a.md"\n'})
    assert _mine(_run(base_broken)) == []


def test_census_counts_by_form_and_bucket(tmp_path: Path) -> None:
    text = 'A = "docs/a.md"\nB = "scripts/engine.py"\nC = "docs/*.md"\n'
    root = _repo(tmp_path, {"scripts/m.py": text}, {"README.md": "y\n"})
    table = rp.census(root)
    assert table[("path", "repository_only")] == 1
    assert table[("path", "core_engine")] == 1 and table[("glob", "repository_only")] == 1
    assert rp.census_lines(root)[-1] == "repository paths gated=1 excused=0"


def test_scanner_is_classified_repository_only() -> None:
    row = release_table.load(_REPO / CLS_PATH).resolve("scripts/checks/hygiene/_repo_paths.py")
    assert row is not None and row.bucket == "repository_only"


def test_pre_globs_cover_counter_inputs() -> None:
    tree = ast.parse((_REPO / "scripts/checks/hygiene/_manifest.py").read_text(encoding="utf-8"))
    globs: tuple[str, ...] = ()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Entry":
            named = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            name = named.get("name")
            if isinstance(name, ast.Constant) and name.value == "validate_file_location_roots":
                globs = ast.literal_eval(named["pre_globs"])
    for path in (CLS_PATH, SA_PATH):
        assert any(fnmatch.fnmatch(path, g) for g in globs), path


def test_live_census_runs() -> None:
    assert rp.census(_REPO)


class _Done:
    def __init__(self, returncode: int = 0, stdout: bytes = b"", stderr: bytes = b"boom") -> None:
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _fake_git(monkeypatch: pytest.MonkeyPatch, answers: dict[str, _Done]) -> None:
    real = rp._git

    def fake(cwd: Path, *args: str):  # type: ignore[no-untyped-def]
        return answers.get(args[0], _Done(0, b"", b"")) if args[0] in answers else real(cwd, *args)

    monkeypatch.setattr(rp, "_git", fake)


def test_unclassified_and_directory_entry_helpers() -> None:
    assert rp._ships(None) is False
    assert rp._entry_excuses(".claude/", ".claude") and rp._entry_excuses(".claude/", ".claude/settings.json")
    assert not rp._entry_excuses(".claude/", ".claudex") and not rp._entry_excuses("AGENTS.md", "CLAUDE.md")


def test_absent_files_read_as_empty(tmp_path: Path) -> None:
    assert rp._load_rows(tmp_path) == []
    assert rp.census(tmp_path) == {}


def test_census_lines_report_a_malformed_classification(tmp_path: Path) -> None:
    root = _repo(tmp_path, {CLS_PATH: "directories: [unclosed\n"}, {"README.md": "y\n"})
    assert rp.census_lines(root)[0].startswith("repository paths: unavailable")


def test_package_module_classified_away_is_skipped(tmp_path: Path) -> None:
    pkg = "packages/ontheloop-py/src/ontheloop/skip.py"
    cls = CLS.replace("files:\n", f"files:\n  {pkg}: repository_only\n")
    root = _repo(tmp_path, {CLS_PATH: cls, pkg: 'X = "docs/a.md"\n'}, {"README.md": "y\n"})
    assert _mine(_run(root)) == []


def test_renamed_module_nets_out(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/a.py": 'X = "docs/a.md"\n'}, {"scripts/a.py": None, "scripts/b.py": 'X = "docs/a.md"\n'})
    _git(root, "mv", "scripts/b.py", "scripts/c.py")
    assert _mine(_run(root)) == []


def test_copy_status_is_read_as_an_added_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {}, {"scripts/c.py": 'X = "docs/a.md"\n'})
    _fake_git(monkeypatch, {"diff": _Done(0, b"C100\0scripts/a.py\0scripts/c.py\0", b"")})
    failed: list[str] = []
    rp.check_repo_paths(root, "origin/main", failed)
    assert any("rose from 0 to 1" in f for f in failed)


def test_a_failed_deletion_listing_is_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {}, {"scripts/c.py": "X = 1\n"})
    real = rp._git
    monkeypatch.setattr(rp, "_git", lambda cwd, *a: _Done(1) if "--deleted" in a else real(cwd, *a))
    failed: list[str] = []
    assert rp.check_repo_paths(root, "origin/main", failed) == 0
    assert failed == ["repository paths: git ls-files --deleted failed: boom"]


def test_a_gated_count_that_cannot_be_made_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {}, {"scripts/c.py": "X = 1\n"})
    _fake_git(monkeypatch, {"ls-tree": _Done(1)})
    with pytest.raises(ValueError, match="git ls-tree origin/main failed: boom"):
        rp.gated_counter(root, "origin/main")
    (root / CLS_PATH).unlink()
    assert rp.gated_counter(root, "origin/main") is rp.none_gated


@pytest.mark.parametrize("failing", ["diff", "ls-files", "ls-tree"])
def test_git_failures_are_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str) -> None:
    root = _repo(tmp_path, {}, {"scripts/c.py": "X = 1\n"})
    answers = {"diff": _Done(0, b"", b""), "ls-files": _Done(0, b"", b""), "ls-tree": _Done(0, b"", b"")}
    answers[failing] = _Done(1)
    real = rp._git

    def fake(cwd: Path, *args: str):  # type: ignore[no-untyped-def]
        if args[0] == failing and (failing != "ls-files" or "--others" in args):
            return answers[failing]
        return real(cwd, *args)

    monkeypatch.setattr(rp, "_git", fake)
    failed: list[str] = []
    assert rp.check_repo_paths(root, "origin/main", failed) >= 0
    assert any("failed: boom" in f for f in failed)
# timing trial, never merged
