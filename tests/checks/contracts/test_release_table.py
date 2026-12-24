"""Mirror test for scripts/checks/contracts/release_table.py (rec-5563)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks.contracts import release_table as rt

TEXT = """
exact_only: [docs/contracts/]
directories:
  docs/: repository_only
  docs/x/: core_engine
  docs/contracts/: repository_only
files:
  docs/a.md: optional_profile
  docs/s.md: {split: [release_schema_defaults, repository_only], rec: rec-7}
  docs/c.md: {candidate: core_engine, rec: rec-8}
"""


def test_resolve_exact_path_wins() -> None:
    table = rt.loads(TEXT)
    assert table.resolve("docs/a.md").bucket == "optional_profile"
    assert table.inherited("docs/a.md").bucket == "repository_only"


def test_resolve_deepest_directory_wins() -> None:
    table = rt.loads(TEXT)
    assert table.resolve("docs/x/y.md").bucket == "core_engine"
    assert table.resolve("docs/z.md").bucket == "repository_only"
    assert table.resolve("other/z.md") is None


def test_resolve_none_under_exact_only() -> None:
    assert rt.loads(TEXT).resolve("docs/contracts/new.yaml") is None


def test_split_and_candidate_rows_resolve_with_parts() -> None:
    table = rt.loads(TEXT)
    split = table.resolve("docs/s.md")
    assert (split.kind, split.parts, split.rec) == ("split", ("release_schema_defaults", "repository_only"), "rec-7")
    cand = table.resolve("docs/c.md")
    assert (cand.kind, cand.bucket, cand.rec) == ("candidate", "core_engine", "rec-8")


def test_load_rejects_malformed_shape(tmp_path: Path) -> None:
    for bad in (
        "files:\n  a: x\n  a: y\n",
        "files:\n  a: {split: [x, y], candidate: z, rec: rec-1}\n",
        "files:\n  a: {split: [x, y], rec: rec-1, extra: 1}\n",
        "files:\n  1: x\n",
        "files:\n  a: {split: x, rec: rec-1}\n",
        "files:\n  a: {candidate: [x], rec: rec-1}\n",
        "files: [a]\n",
        "exact_only: [1]\n",
        "- list\n",
    ):
        with pytest.raises(ValueError):
            rt.loads(bad)
    path = tmp_path / "t.yaml"
    path.write_text("files:\n  a: x\n  a: y\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate key"):
        rt.load(path)


def test_tracked_paths_include_untracked_new_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    git("init", "-q")
    (repo / "committed.txt").write_text("a", encoding="utf-8")
    git("add", "committed.txt")
    git("commit", "-q", "-m", "x")
    (repo / "new.txt").write_text("b", encoding="utf-8")
    assert rt.tracked_paths(repo) == ["committed.txt", "new.txt"]
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ValueError):
        rt.tracked_paths(plain)


def test_cli_path_and_list(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert rt.main(["--path", "scripts/checks/registry.py"]) == 0
    assert capsys.readouterr().out.strip() == "scripts/checks/registry.py core_engine"
    assert rt.main(["--path", "docs/contracts/ports.yaml"]) == 0
    assert (
        capsys.readouterr()
        .out.strip()
        .startswith("docs/contracts/ports.yaml split:release_schema_defaults+repository_only rec-")
    )
    assert rt.main(["--path", "scripts/build_lambda.py"]) == 0
    assert capsys.readouterr().out.strip().startswith("scripts/build_lambda.py candidate:core_engine rec-5815")
    assert rt.main(["--path", "docs/contracts/zz-none.yaml"]) == 0
    assert capsys.readouterr().out.strip() == "docs/contracts/zz-none.yaml unclassified"
    assert rt.main(["--list", "candidate"]) == 0
    assert "scripts/build_lambda.py" in capsys.readouterr().out.splitlines()
    assert rt.main(["--list", "core_engine"]) == 0
    assert "scripts/checks/registry.py" in capsys.readouterr().out.splitlines()
    monkeypatch.setattr(rt, "tracked_paths", lambda root=None: ["docs/contracts/zz-none.yaml"])
    assert rt.main(["--list", "unclassified"]) == 0
    assert capsys.readouterr().out.splitlines() == ["docs/contracts/zz-none.yaml"]


def test_reasoned_row_loads_as_repository_only() -> None:
    table = rt.loads("directories:\n  src/: core_engine\nfiles:\n  src/a.py: {repository_only: one_off, why: x}\n")
    row = table.resolve("src/a.py")
    assert row == rt.Row("bucket", bucket="repository_only")
    assert row.reason == {"repository_only": "one_off", "why": "x"}
    assert rt.describe("src/a.py", row) == "src/a.py repository_only"
