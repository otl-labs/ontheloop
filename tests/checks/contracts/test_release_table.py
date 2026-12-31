"""Mirror test for scripts/checks/contracts/release_table.py (rec-5563)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from scripts.checks.contracts import release_table as rt
from scripts.checks.ops_governance import check_source_registry
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project, with_own_roles
from tests.fixtures.release_table import put
from tests.fixtures.source_registry import write_registry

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


def test_tracked_paths_exclude_deleted_file(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    for name in ("kept.txt", "gone.txt", "staged.txt", "back.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    (tmp_path / "dangling").symlink_to("nowhere")
    git("add", "-A")
    assert rt.deleted_paths(tmp_path) == []
    for name in ("gone.txt", "back.txt"):
        (tmp_path / name).unlink()
    git("rm", "-q", "--cached", "staged.txt")
    (tmp_path / "staged.txt").unlink()
    (tmp_path / "back.txt").write_text("again", encoding="utf-8")
    (tmp_path / "new.txt").write_text("new", encoding="utf-8")
    assert rt.deleted_paths(tmp_path) == ["gone.txt"]
    assert rt.tracked_paths(tmp_path) == ["back.txt", "dangling", "kept.txt", "new.txt"]


def test_cli_path_and_list(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert rt.main(["--path", "scripts/checks/registry.py"]) == 0
    assert capsys.readouterr().out.strip() == "scripts/checks/registry.py core_engine"
    assert rt.main(["--path", "docs/DECISIONS.md"]) == 0
    assert (
        capsys.readouterr()
        .out.strip()
        .startswith("docs/DECISIONS.md split:release_schema_defaults+optional_profile+repository_only rec-")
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


@pytest.mark.parametrize(
    ("contract", "says"),
    [
        ("files:\n  a: x\n  a: y\n", f"{rt.CONTRACT_REL}: duplicate key 'a'"),
        ("files:\n  ? [a]\n  : x\n", f"{rt.CONTRACT_REL}: line 2: a key must be a plain value"),
        ("files: {a: x\n", f"{rt.CONTRACT_REL}: while parsing a flow mapping"),
        ("files: [a]\n", "release_table: files must be a mapping"),
        (None, "No such file or directory"),
    ],
    ids=["duplicate-key", "list-as-key", "no-yaml", "wrong-shape", "missing"],
)
@pytest.mark.parametrize("args", [["--path", "a"], ["--list", "x"]], ids=["path", "list"])
def test_cli_exits_nonzero_on_bad_contract(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    contract: str | None,
    says: str,
) -> None:
    target = tmp_path / rt.CONTRACT_REL
    if contract is not None:
        target.parent.mkdir(parents=True)
        target.write_text(contract, encoding="utf-8")
    monkeypatch.setattr(rt._common, "ROOT", tmp_path)
    assert rt.main(args) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("release_table: ") and err.count("\n") == 1
    assert says in err


def test_cli_exits_nonzero_when_git_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / rt.CONTRACT_REL
    target.parent.mkdir(parents=True)
    target.write_text(TEXT, encoding="utf-8")
    monkeypatch.setattr(rt._common, "ROOT", tmp_path)
    assert rt.main(["--list", "x"]) == 1
    assert capsys.readouterr() == ("", "release_table: git ls-files failed\n")
    assert rt.main(["--path", "docs/a.md"]) == 0


def test_reasoned_row_loads_as_repository_only() -> None:
    table = rt.loads("directories:\n  src/: core_engine\nfiles:\n  src/a.py: {repository_only: one_off, why: x}\n")
    row = table.resolve("src/a.py")
    assert row == rt.Row("bucket", bucket="repository_only")
    assert row.reason == {"repository_only": "one_off", "why": "x"}
    assert rt.describe("src/a.py", row) == "src/a.py repository_only"


@pytest.mark.parametrize(
    ("contract", "rows", "says"),
    [
        ("pins: {}\nfiles: {}\n", "exact_only: []\ndirectories: {}\nfiles: {}\n", "files belongs in"),
        ("pins: {}\n", "directories: {}\nfiles: {}\n", "must hold exactly"),
        ("pins: {}\n", "exact_only: []\ndirectories: {}\nfiles: {}\npins: {}\n", "must hold exactly"),
        ("pins: {}\n", "- a\n", "not a YAML mapping"),
        ("pins: {}\n", "exact_only: []\ndirectories: {}\nfiles: {a: x, a: y}\n", "duplicate key"),
    ],
)
def test_rows_in_two_places_or_half_a_rows_file_are_refused(tmp_path: Path, contract: str, rows: str, says: str) -> None:
    put(tmp_path, rt.CONTRACT_REL, contract)
    put(tmp_path, rt.ROWS_REL, rows)
    with pytest.raises(ValueError, match=says):
        rt.load(tmp_path / rt.CONTRACT_REL)


def test_a_lost_rows_file_is_an_error_and_never_an_empty_table(tmp_path: Path) -> None:
    put(tmp_path, rt.CONTRACT_REL, "pins: {}\n")
    with pytest.raises(ValueError, match="classification_rows"):
        rt.load(tmp_path / rt.CONTRACT_REL)


@pytest.mark.parametrize(
    ("contract", "rows", "says"),
    [
        (b"pins: {}\n", None, f"no {rt.ROWS_REL} stands beside it"),
        (None, None, f"{rt.CONTRACT_REL} cannot be read"),
        (b"pins: \xff\n", None, f"{rt.CONTRACT_REL} cannot be read"),
        (b"pins: {}\n", b"files: \xff\n", f"{rt.ROWS_REL} cannot be read"),
    ],
    ids=["no-rows-file", "no-contract", "contract-not-text", "rows-file-not-text"],
)
def test_a_lost_rows_file_raises_the_tables_value_error(
    tmp_path: Path, contract: bytes | None, rows: bytes | None, says: str
) -> None:
    for rel, body in ((rt.CONTRACT_REL, contract), (rt.ROWS_REL, rows)):
        if body is not None:
            put(tmp_path, rel, "")
            (tmp_path / rel).write_bytes(body)
    with pytest.raises(ValueError, match=re.escape(says)):
        rt.load(tmp_path / rt.CONTRACT_REL)


def test_a_contract_nested_too_deeply_raises_the_tables_value_error(tmp_path: Path) -> None:
    put(tmp_path, "copy/contract.yaml", "files: " + "[" * 3000 + "]" * 3000)
    with pytest.raises(ValueError, match=r"contract\.yaml: nested too deeply to read"):
        rt.load(tmp_path / "copy/contract.yaml")


def test_a_rowless_contract_at_another_path_is_refused(tmp_path: Path) -> None:
    put(tmp_path, "copy/contract.yaml", "pins: {}\n")
    put(tmp_path, rt.ROWS_REL, "exact_only: []\ndirectories: {}\nfiles: {a: core_engine}\n")
    with pytest.raises(ValueError, match=r"contract\.yaml: holds no exact_only, directories, files"):
        rt.load(tmp_path / "copy/contract.yaml")
    put(tmp_path, "copy/contract.yaml", "pins: {}\nfiles: {a: core_engine}\n")
    assert rt.load(tmp_path / "copy/contract.yaml").resolve("a") == rt.Row("bucket", bucket="core_engine")


def test_a_relative_contract_path_still_reads_the_rows_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(tmp_path, rt.CONTRACT_REL, "pins: {}\n")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="classification_rows"):
        rt.load(Path(rt.CONTRACT_REL))


def test_dispatcher_files_resolve_to_one_bucket() -> None:
    table = rt.load()
    shipped = ["scripts/validate.py", "scripts/checks/_scaffolding.py", "scripts/checks/_budget_assertion.py"]
    ours = ["scripts/checks/_repository_steps.py", "scripts/checks/_data_quality.py", "scripts/checks/_terraform.py"]
    assert {path: table.resolve(path) for path in shipped} == dict.fromkeys(shipped, rt.Row("bucket", bucket="core_engine"))
    rows = [table.resolve(path) for path in ours]
    assert {row.bucket for row in rows if row} == {"repository_only"} and all(rows)


def test_the_source_registry_check_reports_a_lost_rows_file_by_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = with_own_roles(make_fixture_project(tmp_path))
    write_registry(root, [])
    contract = root / rt.CONTRACT_REL
    contract.parent.mkdir(parents=True, exist_ok=True)
    contract.write_text("pins: {}\n", encoding="utf-8")
    failed: list[str] = []
    with use_project(root):
        check_source_registry.check_source_registry(failed)
    out = capsys.readouterr().out
    assert failed == ["Source registry CI guard"]
    assert out.count("FAIL:") == 1 and rt.ROWS_REL in out
