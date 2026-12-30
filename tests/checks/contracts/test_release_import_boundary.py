"""validate_release_import_boundary: shipped code gains no import of repository_only code (rec-5814)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from scripts.checks import _common
from scripts.checks.contracts import _manifest as contracts_manifest
from scripts.checks.contracts import release_import_boundary as rib
from scripts.checks.contracts import release_table
from tests.fixtures.declared_testpaths import declare_source_roots

_BODY = "\n".join(f"x{i} = {i}" for i in range(30)) + "\n"
_TABLE = """\
directories:
  .claude/hooks/: core_engine
  packages/: core_engine
  tools/: repository_only
  scripts/: core_engine
  scripts/own/: repository_only
  src/: core_engine
files:
  scripts/cand.py: {candidate: core_engine, rec: rec-1}
  scripts/half.py: {split: [core_engine, repository_only], rec: rec-2}
"""
_FILES = {
    ".importlinter": "[importlinter]\nroot_packages =\n    src\n    scripts\n",
    release_table.CONTRACT_REL: _TABLE,
    ".claude/hooks/hook.py": "def main():\n    from scripts import clean\n",
    "packages/dist/src/lib/__init__.py": "",
    "tools/own_tool.py": "from scripts.own import tool\n",
    "src/__init__.py": "",
    "scripts/__init__.py": "",
    "scripts/clean.py": _BODY,
    "scripts/legacy.py": f"from scripts.own import tool\n{_BODY}",
    "scripts/cand.py": f"import scripts.own.tool\n{_BODY}",
    "scripts/half.py": "",
    "scripts/own/__init__.py": "",
    "scripts/own/tool.py": f"TOOL = 1\n{_BODY}",
    "scripts/own/other.py": "from scripts.own import tool\nOTHER = 2\n",
}


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "-q", "-b", "work")
        for rel, text in _FILES.items():
            self.write(rel, text)
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.path, capture_output=True, check=True)

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "c")

    def write(self, rel: str, text: str) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def move(self, old: str, new: str) -> None:
        text = (self.path / old).read_text(encoding="utf-8")
        (self.path / old).unlink()
        self.write(new, text)

    def write_all(self, files: dict[str, str]) -> None:
        for rel, text in files.items():
            self.write(rel, text)

    def rebase(self) -> None:
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def rows(self, old: str, new: str) -> None:
        assert old in _TABLE
        self.write(release_table.CONTRACT_REL, _TABLE.replace(old, new))

    def check(self) -> list[str]:
        failed: list[str] = []
        rib.validate_release_import_boundary(failed, root=self.path)
        return failed


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", _common.FULL_TIER_PREV_ENV, _common.FULL_TIER_LAST_GREEN_ENV):
        monkeypatch.delenv(name, raising=False)
    return Repo(tmp_path)


def _one(failed: list[str], importer: str, target: str) -> None:
    assert len(failed) == 1, failed
    assert f"{importer} ships but imports {target}, which is repository_only" in failed[0]


def test_planted_core_import_of_repository_only_module_fails(repo: Repo) -> None:
    assert repo.check() == []
    repo.write("scripts/clean.py", f"from scripts.own import tool\n{_BODY}")
    _one(repo.check(), "scripts.clean", "scripts.own.tool")


@pytest.mark.parametrize(
    ("rel", "importer"),
    [
        ("scripts/half.py", "scripts.half"),
        (".claude/hooks/hook.py", ".claude/hooks/hook.py"),
        ("packages/dist/src/lib/__init__.py", "packages/dist/src/lib/__init__.py"),
        ("packages/dist/src/lib/fresh.py", "packages/dist/src/lib/fresh.py"),
        ("scripts/no_init/loose.py", "scripts.no_init.loose"),
    ],
)
@pytest.mark.parametrize(
    "text",
    ["def f():\n    from scripts.own import other\n", "import scripts.own.other\n", "from scripts.own.other import OTHER\n"],
)
def test_split_rows_and_shipped_files_outside_the_roots_are_importers(repo: Repo, rel: str, importer: str, text: str) -> None:
    repo.write(rel, text)
    _one(repo.check(), importer, "scripts.own.other")


def test_a_declared_root_in_a_nested_folder_is_read_on_both_sides(repo: Repo) -> None:
    repo.write(".importlinter", "[importlinter]\nroot_packages =\n    src\n    scripts\n    lib\n")
    declare_source_roots(repo.path, "scripts", "src", "packages/dist/src/lib")
    assert repo.check() == []
    repo.write("packages/dist/src/lib/fresh.py", "import scripts.own.other\n")
    _one(repo.check(), "lib.fresh", "scripts.own.other")
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert repo.check() == []


def test_edge_already_at_the_base_passes_and_cannot_return(repo: Repo) -> None:
    repo.write("scripts/legacy.py", f"from scripts.own import tool\nY = 1\n{_BODY}")
    assert repo.check() == []
    repo.write("scripts/legacy.py", _BODY)
    assert repo.check() == []
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.write("scripts/legacy.py", f"from scripts.own import tool\n{_BODY}")
    _one(repo.check(), "scripts.legacy", "scripts.own.tool")


def test_a_base_with_a_rows_file_is_exported_with_it(repo: Repo) -> None:
    repo.write(release_table.CONTRACT_REL, "pins: {}\n")
    repo.write(release_table.ROWS_REL, f"exact_only: []\n{_TABLE}")
    assert repo.check() == []
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert repo.check() == []
    repo.write("scripts/clean.py", f"from scripts.own import tool\n{_BODY}")
    _one(repo.check(), "scripts.clean", "scripts.own.tool")


def test_removing_one_edge_never_buys_another(repo: Repo) -> None:
    repo.write("scripts/legacy.py", _BODY)
    repo.write("scripts/clean.py", f"from scripts.own import tool\n{_BODY}")
    _one(repo.check(), "scripts.clean", "scripts.own.tool")


def test_reclassified_rows(repo: Repo) -> None:
    repo.rows("files:\n", "files:\n  scripts/own/other.py: core_engine\n")
    _one(repo.check(), "scripts.own.other", "scripts.own.tool")
    repo.rows("files:\n", "files:\n  scripts/own/other.py: core_engine\n  scripts/own/tool.py: core_engine\n")
    assert repo.check() == []
    repo.rows("{candidate: core_engine, rec: rec-1}", "core_engine")
    assert repo.check() == []
    repo.write("scripts/legacy.py", f"from scripts import clean\n{_BODY}")
    repo.rows("files:\n", "files:\n  scripts/clean.py: repository_only\n")
    assert sorted(f.split(" ships")[0].split(": ")[1] for f in repo.check()) == [".claude/hooks/hook.py", "scripts.legacy"]


def test_moved_importer_and_target_carry_their_edge(repo: Repo) -> None:
    repo.move("scripts/legacy.py", "scripts/pkg/renamed.py")
    repo.write("scripts/pkg/__init__.py", "")
    assert repo.check() == []
    repo.move("scripts/own/tool.py", "scripts/own/kit.py")
    repo.write("scripts/pkg/renamed.py", f"from scripts.own import kit\n{_BODY}")
    repo.write("scripts/cand.py", f"import scripts.own.kit\n{_BODY}")
    repo.write("scripts/own/other.py", "OTHER = 2\n")
    assert repo.check() == []


def test_move_detection_failure_is_reported(repo: Repo) -> None:
    repo.move("scripts/legacy.py", "scripts/renamed.py")
    assert repo.check() == []
    repo.git("init", "-q", "nested")
    (error,) = repo.check()
    assert "move detection failed: git add exited 128 (" in error and "ships but imports" not in error


def test_copy_that_keeps_the_old_importer_fails(repo: Repo) -> None:
    repo.write("scripts/copied.py", (repo.path / "scripts/legacy.py").read_text(encoding="utf-8"))
    _one(repo.check(), "scripts.copied", "scripts.own.tool")


def test_module_split_into_a_package_keeps_one_edge(repo: Repo) -> None:
    repo.git("rm", "-q", "scripts/legacy.py")
    repo.write("scripts/legacy/__init__.py", "from scripts.legacy.part import x1\n")
    repo.write("scripts/legacy/part.py", "from scripts.own import tool\nx1 = 1\n")
    assert repo.check() == []
    repo.write("scripts/legacy/more.py", "from scripts.own import tool\n")
    assert len(repo.check()) == 1


_IMPORTS = "from scripts.own import tool\n"


@pytest.mark.parametrize(
    ("before", "after", "second", "edge"),
    [
        (
            {"packages/dist/src/lib/old.py": f"{_IMPORTS}{_BODY}"},
            {"packages/dist/src/lib/old/__init__.py": "", "packages/dist/src/lib/old/part.py": _IMPORTS},
            {"packages/dist/src/lib/old/third.py": _IMPORTS},
            ("packages/dist/src/lib/old/third.py", "scripts.own.tool"),
        ),
        (
            {"tools/old.py": _BODY, "scripts/clean.py": f"import tools.old\n{_BODY}"},
            {"tools/old/__init__.py": "", "tools/old/part.py": "", "scripts/clean.py": f"import tools.old.part\n{_BODY}"},
            {"tools/old/third.py": "", "scripts/clean.py": f"import tools.old.part, tools.old.third\n{_BODY}"},
            ("scripts.clean", "tools/old/third.py"),
        ),
        (
            {"scripts/own/loose/old.py": _BODY, "scripts/clean.py": f"import scripts.own.loose.old\n{_BODY}"},
            {
                "scripts/own/loose/old/__init__.py": "",
                "scripts/own/loose/old/part.py": "",
                "scripts/clean.py": f"import scripts.own.loose.old.part\n{_BODY}",
            },
            {
                "scripts/own/loose/old/third.py": "",
                "scripts/clean.py": f"import scripts.own.loose.old.part, scripts.own.loose.old.third\n{_BODY}",
            },
            ("scripts.clean", "scripts.own.loose.old.third"),
        ),
    ],
    ids=["importer-by-path", "target-by-path", "target-in-a-plain-folder"],
)
def test_a_split_outside_the_roots_keeps_one_edge(
    repo: Repo, before: dict[str, str], after: dict[str, str], second: dict[str, str], edge: tuple[str, str]
) -> None:
    repo.write_all(before)
    repo.rebase()
    old = next(iter(before))
    repo.git("rm", "-q", old)
    repo.write_all(after)
    assert repo.check() == []
    repo.write_all(second)
    _one(repo.check(), *edge)


@pytest.mark.parametrize(
    ("before", "after", "edge"),
    [
        (
            {"packages/dist/src/lib/old.py": f"{_IMPORTS}{_BODY}", "packages/dist/src/lib/old/__init__.py": ""},
            {"packages/dist/src/lib/old/part.py": _IMPORTS},
            ("packages/dist/src/lib/old/part.py", "scripts.own.tool"),
        ),
        (
            {"packages/dist/src/lib/old.py": f"{_IMPORTS}{_BODY}"},
            {
                "packages/dist/src/lib/old.py": _BODY,
                "packages/dist/src/lib/old/__init__.py": "",
                "packages/dist/src/lib/old/part.py": _IMPORTS,
            },
            ("packages/dist/src/lib/old/part.py", "scripts.own.tool"),
        ),
        (
            {"scripts/own/loose/old.py": _BODY, "scripts/clean.py": f"import scripts.own.loose.old\n{_BODY}"},
            {
                "scripts/own/loose/old.py": _BODY,
                "scripts/own/loose/old/__init__.py": "",
                "scripts/own/loose/old/part.py": "",
                "scripts/clean.py": f"import scripts.own.loose.old.part\n{_BODY}",
            },
            ("scripts.clean", "scripts.own.loose.old.part"),
        ),
        (
            {"packages/dist/src/lib/old.py": f"{_IMPORTS}{_BODY}"},
            {"packages/dist/src/lib/old/part.py": _IMPORTS},
            ("packages/dist/src/lib/old/part.py", "scripts.own.tool"),
        ),
        (
            {"packages/dist/src/lib/old.py": f"{_IMPORTS}{_BODY}"},
            {"packages/dist/src/lib/older/__init__.py": "", "packages/dist/src/lib/older/part.py": _IMPORTS},
            ("packages/dist/src/lib/older/part.py", "scripts.own.tool"),
        ),
    ],
    ids=[
        "the-package-was-already-there",
        "the-importer-is-still-there",
        "the-target-is-still-there",
        "the-folder-is-no-package",
        "the-name-only-begins-alike",
    ],
)
def test_a_split_pays_only_for_the_module_it_replaced(
    repo: Repo, before: dict[str, str], after: dict[str, str], edge: tuple[str, str]
) -> None:
    repo.write_all(before)
    repo.rebase()
    old = next(iter(before))
    if old not in after:
        repo.git("rm", "-q", old)
    repo.write_all(after)
    _one(repo.check(), *edge)


@pytest.mark.parametrize(
    ("break_it", "says"),
    [
        (lambda r: r.git("update-ref", "-d", "refs/remotes/origin/main"), "no diff base resolves"),
        (lambda r: r.write("scripts/clean.py", "def (\n"), "the import graph could not be built"),
        (lambda r: r.write(release_table.CONTRACT_REL, "files: []\n"), "this tree: ValueError"),
        (lambda r: r.write(".importlinter", "[importlinter]\nroot_packages =\n    gone\n"), "not at the top of the tree"),
    ],
)
def test_an_unreadable_side_fails(repo: Repo, break_it, says: str) -> None:  # type: ignore[no-untyped-def]
    break_it(repo)
    failed = repo.check()
    assert len(failed) == 1 and says in failed[0], failed


def test_an_unreadable_base_fails(repo: Repo) -> None:
    repo.write(release_table.CONTRACT_REL, "files: []\n")
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.write(release_table.CONTRACT_REL, _TABLE)
    failed = repo.check()
    assert len(failed) == 1 and "diff base" in failed[0], failed


def test_live_tree_reads_and_the_check_never_ships(capsys: pytest.CaptureFixture[str]) -> None:
    side = rib.read_side(_common.ROOT)
    assert "scripts.validate" in side.imports and ".claude/hooks/merge_gate.py" in side.imports
    assert "scripts.session.merge_checks" in side.imports[".claude/hooks/merge_gate.py"]
    table = release_table.load()
    shipped = {f for f in rib._python_files(_common.ROOT) if rib._ships(table.resolve(f))}
    assert "packages/ontheloop-py/src/ontheloop/__init__.py" in shipped
    assert {rib._node(f, side.roots) for f in shipped} <= set(side.imports)
    row = table.resolve("scripts/checks/contracts/release_import_boundary.py")
    assert row is not None and row.bucket == rib.REPOSITORY_ONLY
    assert rib.main(["--list"]) == 0
    assert f"{len(side.edges)} edge(s)" in capsys.readouterr().out


def test_registered_ungated_in_both_tiers() -> None:
    name = "validate_release_import_boundary"
    entry = next(e for e in contracts_manifest.ENTRIES if e.name == name)
    assert entry.pre and entry.pre_globs is None and entry.full_segment == "full_after_lint"


def test_relative_import_in_a_file_outside_the_graph_is_resolved(repo: Repo) -> None:
    repo.write("scripts/no_init/loose.py", "from ..own import other\n")
    _one(repo.check(), "scripts.no_init.loose", "scripts.own.other")


def test_names_beside_a_submodule_still_import_the_module(repo: Repo) -> None:
    repo.write(".claude/hooks/hook.py", "from scripts.own import tool, NAME\n")
    assert sorted(f.split(" imports ")[1].split(",")[0] for f in repo.check()) == ["scripts.own", "scripts.own.tool"]


def test_an_unreadable_tree_is_declared_skipped(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    reasons: list[str] = []
    monkeypatch.setattr(rib.registry, "skipped", reasons.append)
    repo.write("scripts/clean.py", "def (\n")
    assert repo.check() and reasons == ["this tree cannot be read"]


def test_a_file_with_no_table_row_is_not_an_importer(repo: Repo) -> None:
    repo.write("elsewhere/script.py", "from scripts.own import tool\n")
    assert repo.check() == []


def test_a_tree_git_cannot_list_fails(repo: Repo) -> None:
    (repo.path / ".git").rename(repo.path / "git-gone")
    failed = repo.check()
    assert len(failed) == 1 and "the Python files cannot be listed" in failed[0], failed


@pytest.mark.parametrize(
    ("missing", "says"),
    [(".importlinter", ".importlinter cannot be read"), (release_table.CONTRACT_REL, "the tree cannot be exported")],
)
def test_a_base_without_an_input_fails(repo: Repo, missing: str, says: str) -> None:
    repo.git("rm", "-q", "--cached", missing)
    repo.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "drop")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    failed = repo.check()
    assert len(failed) == 1 and "diff base" in failed[0] and says in failed[0], failed


def _links_out_of_the_tree(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo.path / "tools/link.py").symlink_to("/nowhere/x.py")
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")


def _exports(change: Callable[[bytes], bytes]) -> Callable[[Repo, pytest.MonkeyPatch], None]:
    def arrange(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
        real = _common.run

        def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
            result = real(command, **kwargs)
            if command[:2] == ["git", "archive"]:
                result.stdout = change(result.stdout)
            return result

        monkeypatch.setattr(rib._common, "run", run)

    return arrange


def _has_no_room(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*args: Any, **kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(rib.tarfile.TarFile, "extractall", full)


@pytest.mark.parametrize(
    ("arrange", "says"),
    [
        (_links_out_of_the_tree, "AbsoluteLinkError: 'tools/link.py' is a link to an absolute path"),
        (_exports(lambda data: b""), "ReadError: empty file"),
        (_exports(lambda data: data[: len(data) // 2 + 100]), "ReadError: unexpected end of data"),
        (_exports(lambda data: b"not an archive" * 100), "ReadError: invalid header"),
        (_has_no_room, "OSError: [Errno 28] No space left on device"),
    ],
    ids=["link-out-of-the-tree", "empty", "cut-short", "not-an-archive", "disk-full"],
)
def test_a_bad_base_archive_is_reported(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, arrange: Callable[[Repo, pytest.MonkeyPatch], None], says: str
) -> None:
    arrange(repo, monkeypatch)
    failed = repo.check()
    assert len(failed) == 1 and ": diff base " in failed[0], failed
    assert failed[0].endswith(f": the tree cannot be unpacked: {says}")


def test_a_base_resolver_error_is_reported(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    def unusable(root: Path | None = None) -> str:
        raise RuntimeError("push range unknown")

    monkeypatch.setattr(rib._common, "status_diff_base", unusable)
    failed = repo.check()
    assert len(failed) == 1 and "no usable diff base: push range unknown" in failed[0], failed


@pytest.mark.parametrize(
    ("row", "files", "importer", "target"),
    [
        (
            "",
            {"scripts/own/loose/priv.py": "", "scripts/clean.py": "from scripts.own.loose import priv\n"},
            "scripts.clean",
            "scripts.own.loose.priv",
        ),
        (
            ".claude/hooks/priv.py",
            {".claude/hooks/priv.py": "", ".claude/hooks/hook.py": "import priv\n"},
            ".claude/hooks/hook.py",
            ".claude/hooks/priv.py",
        ),
        (
            "packages/dist/src/lib/priv.py",
            {"packages/dist/src/lib/priv.py": "", "packages/dist/src/lib/use.py": "from . import priv\n"},
            "packages/dist/src/lib/use.py",
            "packages/dist/src/lib/priv.py",
        ),
        (
            "packages/dist/src/lib/priv.py",
            {"packages/dist/src/lib/priv.py": "", "packages/dist/src/lib/use.py": "from lib import priv\n"},
            "packages/dist/src/lib/use.py",
            "packages/dist/src/lib/priv.py",
        ),
        ("", {"scripts/clean.py": "import tools.own_tool\n"}, "scripts.clean", "tools/own_tool.py"),
    ],
)
def test_a_target_outside_the_linter_graph_is_seen(
    repo: Repo, row: str, files: dict[str, str], importer: str, target: str
) -> None:
    if row:
        repo.rows("files:\n", f"files:\n  {row}: repository_only\n")
    for rel, text in files.items():
        repo.write(rel, text)
    _one(repo.check(), importer, target)


_PUB_ROWS = "files:\n  scripts/own/pub.py: core_engine\n  scripts/own/deep/pub.py: core_engine\n  tools/pub.py: core_engine\n"


def _shipped_under(repo: Repo, package_init: str, text: str) -> None:
    """A shipping module in each repository_only package, already at the base, and one package __init__.py."""
    repo.rows("files:\n", _PUB_ROWS)
    repo.write_all({"scripts/own/pub.py": "PUB = 1\n", "scripts/own/deep/pub.py": "", "tools/pub.py": "", package_init: text})
    repo.rebase()


@pytest.mark.parametrize(
    ("package_init", "text", "target"),
    [
        ("scripts/own/__init__.py", "import scripts.own.pub\n", "scripts.own"),
        ("scripts/own/__init__.py", "from scripts.own import pub\n", "scripts.own"),
        ("scripts/own/__init__.py", "def f():\n    from scripts.own.pub import PUB\n", "scripts.own"),
        ("scripts/own/__init__.py", "from scripts.own.deep import pub\n", "scripts.own"),
        ("tools/__init__.py", "import tools.pub\n", "tools/__init__.py"),
    ],
)
def test_a_repository_only_parent_package_is_an_edge(repo: Repo, package_init: str, text: str, target: str) -> None:
    _shipped_under(repo, package_init, "READY = 1\n")
    assert repo.check() == []
    repo.write("scripts/clean.py", text)
    _one(repo.check(), "scripts.clean", target)


def test_parent_package_edges_at_the_base_pass_and_a_new_one_fails(repo: Repo) -> None:
    _shipped_under(repo, "scripts/own/__init__.py", "READY = 1\n")
    repo.write("scripts/clean.py", "from scripts.own import pub\n")
    repo.rebase()
    assert ("scripts.clean", "scripts.own") in rib.read_side(repo.path).edges
    repo.write("scripts/clean.py", "from scripts.own import pub\nfrom scripts.own.deep import pub as deep\n")
    assert repo.check() == []
    repo.write(".claude/hooks/hook.py", "from scripts.own import pub\n")
    _one(repo.check(), ".claude/hooks/hook.py", "scripts.own")


@pytest.mark.parametrize(
    ("text", "statement"),
    [("", "__all__: list[str] = []\n"), ('\ufeff"""Only a docstring."""\n', "from __future__ import annotations\n")],
)
def test_a_parent_package_that_runs_nothing_is_no_edge_until_it_gains_a_statement(
    repo: Repo, text: str, statement: str
) -> None:
    _shipped_under(repo, "scripts/own/__init__.py", text)
    repo.write("scripts/clean.py", "from scripts.own import pub\n")
    assert repo.check() == []
    repo.rebase()
    repo.write("scripts/own/__init__.py", text + statement)
    found = sorted(f.split(" ships but imports ")[0].split(": ")[1] for f in repo.check())
    assert found == ["scripts.clean", "scripts.own.deep.pub", "scripts.own.pub"]


def test_a_new_shipped_module_under_a_repository_only_package_is_an_edge(repo: Repo) -> None:
    repo.rows("files:\n", "files:\n  scripts/own/pub.py: core_engine\n  packages/dist/src/lib/__init__.py: repository_only\n")
    repo.write_all({"scripts/own/__init__.py": "READY = 1\n", "packages/dist/src/lib/__init__.py": "READY = 1\n"})
    repo.rebase()
    repo.write("scripts/own/pub.py", "")
    _one(repo.check(), "scripts.own.pub", "scripts.own")
    repo.rebase()
    repo.write("packages/dist/src/lib/sub/__init__.py", "")
    _one(repo.check(), "packages/dist/src/lib/sub/__init__.py", "packages/dist/src/lib/__init__.py")


def test_an_unreadable_parent_package_fails(repo: Repo) -> None:
    repo.write("tools/__init__.py", "def broken(:\n")
    failed = repo.check()
    assert len(failed) == 1 and "this tree: SyntaxError" in failed[0], failed
