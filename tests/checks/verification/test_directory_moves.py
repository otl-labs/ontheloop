"""The pair rule of a declared folder move (rec-6324): pure cases on mappings, readers on a temporary git repo."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.checks.verification import directory_moves as dm
from scripts.paths import contract_rel, role_rel

RULE = dm.Rule(("scripts/", "tests/"), ("docs/plans/", "docs/DECISIONS.md"), ("risk_scoring",))
MOVE = dm.Move("old/", "new/")
FILE = ("100644", "h1")
BASE = {"old/a.txt": FILE, "old/sub/b.txt": ("100755", "h2")}
HEAD = {"new/a.txt": FILE, "new/sub/b.txt": ("100755", "h2")}
_ROW = {"trigger": {"kind": dm.KIND, "refused_roots": ["scripts/"], "record_roots": ["docs/plans/"]}}
_CONTRACT = {"sanction_rows": {"declared_directory_move": _ROW}}
_CAPS = {"boundary_patterns": ["risk_scoring"]}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    _git(repo, "config", "commit.gpgsign", "false")
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _ruled_repo(tmp_path: Path, contract: object = _CONTRACT, caps: object = _CAPS) -> Path:
    return _repo(
        tmp_path,
        {
            contract_rel("implement-scope-boundary.yaml"): yaml.dump(contract),
            role_rel("executor_capabilities"): yaml.dump(caps),
        },
    )


def test_identical_pair_is_paired() -> None:
    assert dm.pairs({**BASE, "z.txt": FILE}, HEAD, [MOVE], RULE) == {*BASE, *HEAD}


def test_changed_bytes_not_paired() -> None:
    head = {**HEAD, "new/a.txt": ("100644", "other")}
    assert dm.pairs(BASE, head, [MOVE], RULE) == {"old/sub/b.txt", "new/sub/b.txt"}


def test_changed_mode_not_paired() -> None:
    head = {**HEAD, "new/sub/b.txt": ("100644", "h2")}
    assert dm.pairs(BASE, head, [MOVE], RULE) == {"old/a.txt", "new/a.txt"}


def test_target_present_at_base_refuses_move() -> None:
    base = {**BASE, "new/old.txt": FILE}
    assert "already holds" in (dm.refusal(MOVE, RULE, base, HEAD) or "")
    assert dm.pairs(base, HEAD, [MOVE], RULE) == set()


def test_source_left_at_head_refuses_move() -> None:
    head = {**HEAD, "old/left.txt": FILE}
    assert "still holds" in (dm.refusal(MOVE, RULE, BASE, head) or "")
    assert dm.pairs(BASE, head, [MOVE], RULE) == set()


def test_refused_root_refuses_move() -> None:
    move = dm.Move("scripts/old/", "ontheloop/new/")
    assert "refused root" in (dm.refusal(move, RULE, {}, {}) or "")
    assert dm.pairs({"scripts/old/a": FILE}, {"ontheloop/new/a": FILE}, [move], RULE) == set()


def test_move_into_refused_root_refused() -> None:
    assert "refused root" in (dm.refusal(dm.Move("ontheloop/old/", "tests/new/"), RULE, {}, {}) or "")


def test_nested_folders_refuse_move() -> None:
    assert "inside" in (dm.refusal(dm.Move("a/", "a/b/"), RULE, {}, {}) or "")
    assert "inside" in (dm.refusal(dm.Move("a/b/", "a/"), RULE, {}, {}) or "")
    assert dm.refusal(MOVE, RULE, BASE, HEAD) is None


def test_boundary_pattern_file_left_unpaired() -> None:
    base = {**BASE, "old/risk_scoring_x.py": FILE}
    head = {**HEAD, "new/risk_scoring_x.py": FILE}
    assert dm.pairs(base, head, [MOVE], RULE) == {*BASE, *HEAD}


def test_missing_rule_row_honours_no_move(tmp_path: Path) -> None:
    notes: list[str] = []
    assert dm.load_rule({"sanction_rows": {}}, _CAPS, notes) is None and "0 rule rows" in notes[0]
    assert dm.load_rule(_CONTRACT, None) is None
    repo = _repo(tmp_path, {"README.md": "x"})
    rows = [{"file": "old/", "action": "Delete", "moved_to": "new/"}]
    assert dm.evaluate(repo, "HEAD", rows) == (
        [],
        [f"{dm.KIND}: rule or executor capabilities file absent at HEAD -- no folder move is honoured"],
        [],
    )


def test_declared_moves_reads_only_moved_to_rows() -> None:
    class Row:
        file, action, moved_to, old_path_kept_in = "m/", "Delete", "n/", ["k.md"]

    rows = [
        {"file": "a/", "action": "Delete", "moved_to": "b/", "old_path_kept_in": ["x.md"]},
        {"file": "c/", "action": "Delete"},
        {"file": "d/", "action": "Modify", "moved_to": "e/"},
        {"file": "f", "action": "Delete", "moved_to": "g/"},
        {"file": "h/", "action": "Delete", "moved_to": 3},
        Row(),
    ]
    assert dm.declared_moves(rows) == [dm.Move("a/", "b/", ("x.md",)), dm.Move("m/", "n/", ("k.md",))]


def test_stale_hits_skip_record_roots_and_kept_in(tmp_path: Path) -> None:
    files = {
        "docs/plans/P.yaml": "old/ here",
        "docs/DECISIONS.md": "old/",
        "kept.md": "old/",
        "bad.py": "x = 'old/a'",
        "ok.md": "x",
    }
    repo = _repo(tmp_path, files)
    (repo / "untracked.md").write_text("see old now", encoding="utf-8")
    move = dm.Move("old/", "new/", ("kept.md",))
    assert dm.stale_hits(repo, move, RULE) == ["bad.py", "untracked.md"]
    ruled = _ruled_repo(tmp_path / "r", {"sanction_rows": {"x": _ROW}}, _CAPS)
    (ruled / "stale.md").write_text("old/", encoding="utf-8")
    rows = [{"file": "old/", "action": "Delete", "moved_to": "new/"}]
    paths, notes, findings = dm.evaluate(ruled, "HEAD", rows)
    assert paths == [] and notes == [] and len(findings) == 1 and "stale.md" in findings[0]


def test_tree_entries_reads_mode_and_blob(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"old/a.txt": "one", "old/s/b.sh": "two", "other.txt": "3"})
    entries = dm.tree_entries(repo, "HEAD", ["old/"])
    assert set(entries) == {"old/a.txt", "old/s/b.sh"}
    assert entries["old/a.txt"] == ("100644", _git(repo, "rev-parse", "HEAD:old/a.txt"))


def test_worktree_entries_hash_untracked_and_modes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"new/a.txt": "one", "new/gone.txt": "x", ".gitignore": "ignored.txt\n"})
    (repo / "new/run.sh").write_text("echo", encoding="utf-8")
    os.chmod(repo / "new/run.sh", 0o755)
    (repo / "new/ignored.txt").write_text("i", encoding="utf-8")
    os.symlink("a.txt", repo / "new/link")
    (repo / "new/gone.txt").unlink()
    entries = dm.worktree_entries(repo, ["new/"])
    assert set(entries) == {"new/a.txt", "new/run.sh", "new/link"}
    assert entries["new/a.txt"] == ("100644", _git(repo, "rev-parse", "HEAD:new/a.txt"))
    assert entries["new/run.sh"][0] == "100755"
    assert entries["new/link"] == (
        "120000",
        subprocess.run(
            ["git", "hash-object", "--stdin"], cwd=repo, input="a.txt", capture_output=True, text=True
        ).stdout.strip(),
    )
    assert dm.worktree_entries(repo, ["nothing/"]) == {}


def test_rule_at_reads_both_files_at_ref(tmp_path: Path) -> None:
    repo = _ruled_repo(tmp_path)
    rule = dm.rule_at(repo, "HEAD")
    assert rule == dm.Rule(("scripts/",), ("docs/plans/",), ("risk_scoring",))
    (repo / contract_rel("implement-scope-boundary.yaml")).write_text("sanction_rows: {}", encoding="utf-8")
    assert dm.rule_at(repo, "HEAD") == rule
    (repo / role_rel("executor_capabilities")).write_text("a: [", encoding="utf-8")
    _git(repo, "commit", "-qam", "bad")
    with pytest.raises(dm.DirectoryMoveReadError):
        dm.rule_at(repo, "HEAD")


def test_stale_hits_match_folder_not_prefix_sibling(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "a.md": "cfg/old",
            "b.md": "cfg/old/x",
            "c.md": "cfg/older/x",
            "d.md": "cfg/old-two",
            "e.md": "(cfg/old)",
            "f.md": "cfgXold",
        },
    )
    assert dm.stale_hits(repo, dm.Move("cfg/old/", "cfg/new/"), RULE) == ["a.md", "b.md", "e.md"]


def test_git_read_failure_raises(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a": "x"})
    with pytest.raises(dm.DirectoryMoveReadError):
        dm.tree_entries(repo, "no-such-ref", ["a"])
    with pytest.raises(dm.DirectoryMoveReadError):
        dm.stale_hits(tmp_path / "missing", MOVE, RULE)
    with pytest.raises(dm.DirectoryMoveReadError):
        dm.worktree_entries(tmp_path / "missing", ["a"])


def test_evaluate_reports_git_read_failure(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a": "x"})
    rows = [{"file": "old/", "action": "Delete", "moved_to": "new/"}]
    paths, _notes, findings = dm.evaluate(repo, "no-such-ref", rows)
    assert paths == [] and len(findings) == 1 and "could not read git state" in findings[0]
    ruled = _ruled_repo(tmp_path / "r")
    _paths, notes, _f = dm.evaluate(ruled, "HEAD", [{"file": "scripts/o/", "action": "Delete", "moved_to": "n/"}])
    assert len(notes) == 1 and "refused" in notes[0]


def test_duplicate_rule_rows_honour_no_move() -> None:
    contract = {"sanction_rows": {"one": _ROW, "two": _ROW}}
    notes: list[str] = []
    assert dm.load_rule(contract, _CAPS, notes) is None
    assert "2 rule rows" in notes[0]


def test_rule_row_malformed_lists_honour_no_move(tmp_path: Path) -> None:
    def contract(**trigger: object) -> dict:
        return {"sanction_rows": {"r": {"trigger": {"kind": dm.KIND, **trigger}}}}

    good = {"refused_roots": ["scripts/"], "record_roots": ["docs/plans/"]}
    for bad in (
        {"record_roots": ["d/"]},
        {**good, "refused_roots": "scripts/"},
        {**good, "refused_roots": []},
        {**good, "record_roots": [3]},
    ):
        assert dm.load_rule(contract(**bad), _CAPS) is None
    assert dm.load_rule(contract(**good), {"boundary_patterns": []}) is None
    assert dm.load_rule(contract(**good), {"boundary_patterns": "x"}) is None
    assert dm.load_rule(["not", "a", "mapping"], _CAPS) is None
    assert dm.load_rule(contract(**good), _CAPS) is not None
    repo = _ruled_repo(tmp_path)
    (repo / contract_rel("implement-scope-boundary.yaml")).write_text("a: [", encoding="utf-8")
    _git(repo, "commit", "-qam", "bad")
    rows = [{"file": "old/", "action": "Delete", "moved_to": "new/"}]
    assert len(dm.evaluate(repo, "HEAD", rows)[2]) == 1


def test_evaluate_without_moves_reads_nothing(tmp_path: Path) -> None:
    assert dm.evaluate(tmp_path / "not-a-repo", "no-such-ref", [{"file": "a.py", "action": "Modify"}]) == ([], [], [])
