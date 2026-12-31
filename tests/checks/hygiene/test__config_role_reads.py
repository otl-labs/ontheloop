"""Mirror test for _config_role_reads (rec-6110): one case per load outcome over synthetic two-commit repos."""

from __future__ import annotations

import importlib
import subprocess
from pathlib import Path

import pytest

leg = importlib.import_module("scripts.checks.hygiene._config_role_reads")
rp = importlib.import_module("scripts.checks.hygiene._repo_paths")
ROLES_PATH = "packages/ontheloop-py/src/ontheloop/paths/roles.yaml"
CLS_PATH = "docs/contracts/release-classification.yaml"
FILES_PATH = "packages/ontheloop-py/src/ontheloop/paths/files.yaml"
CLS = "directories:\n  scripts/: repository_only\n  src/: repository_only\n  config/: repository_only\nfiles: {}\n"
ROOTS = "roots: {project: project_root, instance: instance_root, runtime: runtime_root, release: release_root}\n"
ROLES = (
    ROOTS + "roles:\n"
    "  cap: {root: project, path: config/cap.yaml, required: true}\n"
    "  dq: {root: project, path: config/dq/, required: true}\n"
    "  dq_ops: {root: project, path: config/dq/ops.yaml, required: true}\n"
    "  scratch: {root: runtime, path: scratch/, required: false}\n"
    "  svd: {root: release, path: config/svd.yaml, required: true}\n"
)
INSTANCE_ROLES = ROLES + "  inst: {root: instance, path: inst.yaml, required: true}\n"
BASE: dict[str, str | None] = {
    "config/cap.yaml": "x: 1\n",
    "config/svd.yaml": "x: 1\n",
    "config/dq/ops.yaml": "x: 1\n",
    "scripts/__init__.py": "",
    "src/__init__.py": "",
    CLS_PATH: CLS,
    ROLES_PATH: ROLES,
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _write(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        target = root / rel
        if text is None:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _repo(tmp_path: Path, base: dict[str, str | None], branch: dict[str, str | None]) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(root, "config", key, value)
    _write(root, {**BASE, **base})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "branch", "basebranch")
    _write(root, branch)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", "branch")
    return root


def _run(root: Path) -> tuple[list[str], int]:
    failed: list[str] = []
    scanned = leg.check_config_role_reads(root, "basebranch", failed)
    return failed, scanned


def test_both_tables_absent_counts_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, {ROLES_PATH: None}, {"scripts/m.py": 'X = "config/cap.yaml"\n'})
    assert _run(root) == ([], 0)
    assert "no role surface" in str(leg.census_count(root))


def test_table_deleted_at_head_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {ROLES_PATH: None})
    failed, _ = _run(root)
    assert len(failed) == 1 and "absent at head" in failed[0]


def test_release_table_absent_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {CLS_PATH: None})
    failed, _ = _run(root)
    assert len(failed) == 1 and CLS_PATH in failed[0]
    assert CLS_PATH in str(leg.census_count(root))


@pytest.mark.parametrize(
    "path, text",
    [
        (ROLES_PATH, "roots: [unclosed\n"),
        (ROLES_PATH, "roots: {project: elsewhere}\nroles: {}\n"),
        (CLS_PATH, "directories: [unclosed\n"),
    ],
)
def test_unparseable_table_fails(tmp_path: Path, path: str, text: str) -> None:
    root = _repo(tmp_path, {}, {path: text})
    failed, _ = _run(root)
    assert len(failed) == 1 and path in failed[0] and "rose" not in failed[0]


def test_empty_role_table_counts_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {ROLES_PATH: ROOTS + "roles: {}\n", "scripts/m.py": 'X = "config/cap.yaml"\n'})
    assert _run(root) == ([], 0)


def test_unresolvable_root_with_instance_role_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {ROLES_PATH: INSTANCE_ROLES})
    failed, _ = _run(root)
    assert len(failed) == 1 and "project root does not resolve" in failed[0]


def test_instance_role_counts_under_its_root(tmp_path: Path) -> None:
    files = {
        FILES_PATH: "files: {project_file: ontheloop/project.yaml, local_root: ontheloop/.local/}\n",
        "ontheloop/project.yaml": "schema_version: 1\n",
        "ontheloop/inst.yaml": "x: 1\n",
    }
    root = _repo(tmp_path, {**files, ROLES_PATH: INSTANCE_ROLES}, {"scripts/m.py": 'X = "ontheloop/inst.yaml"\n'})
    failed, scanned = _run(root)
    assert scanned == 1 and len(failed) == 1 and "ontheloop/inst.yaml" in failed[0]


def test_role_of_the_projects_own_table_counts(tmp_path: Path) -> None:
    files = {
        FILES_PATH: "files: {project_file: ontheloop/project.yaml, local_root: ontheloop/.local/}\n",
        "ontheloop/project.yaml": "schema_version: 1\n",
        "ontheloop/paths/roles.yaml": "roles:\n  inst: {root: instance, path: inst.yaml, required: true}\n",
        "ontheloop/inst.yaml": "x: 1\n",
    }
    root = _repo(tmp_path, files, {"scripts/m.py": 'X = "ontheloop/inst.yaml"\n'})
    failed, scanned = _run(root)
    assert scanned == 1 and len(failed) == 1 and "ontheloop/inst.yaml" in failed[0]


def test_release_role_counts(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {"scripts/m.py": 'X = "config/svd.yaml"\n'})
    failed, _ = _run(root)
    assert len(failed) == 1 and "config/svd.yaml" in failed[0]
    assert leg.census_count(root) == 1


def test_tracked_listing_failure_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path, {}, {})

    def boom(_root: Path) -> list[str]:
        raise ValueError("git ls-files failed")

    monkeypatch.setattr(leg.release_table, "tracked_paths", boom)
    failed, _ = _run(root)
    assert len(failed) == 1 and "git ls-files failed" in failed[0]


def test_lambda_packaged_module_is_skipped_unless_manifests_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, {}, {"src/h.py": 'X = "config/cap.yaml"\n'})
    assert _run(root) == ([], 0)
    monkeypatch.setattr(leg, "_lambda_packaged", list)
    failed, scanned = _run(root)
    assert scanned == 1 and len(failed) == 1


def test_unparseable_head_module_fails_and_base_counts_zero(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/m.py": "def (\n"}, {"scripts/m.py": 'X = "config/cap.yaml"\n', "scripts/n.py": "def (\n"})
    failed, _ = _run(root)
    assert any("scripts/n.py does not parse" in f for f in failed)
    assert any("scripts/m.py reads roled config files" in f for f in failed)


@pytest.mark.parametrize("verb", ["diff", "ls-tree", "show"])
def test_git_failure_fails_naming_the_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    root = _repo(tmp_path, {"scripts/m.py": "X = 1\n"}, {"scripts/m.py": "X = 2\n"})
    real = rp._git

    def flaky(cwd: Path, *args: str):  # type: ignore[no-untyped-def]
        return real(cwd, args[0], "--no-such-flag") if args[0] == verb else real(cwd, *args)

    monkeypatch.setattr(rp, "_git", flaky)
    failed, _ = _run(root)
    assert len(failed) == 1 and failed[0].startswith("config role reads:") and verb in failed[0]


def test_join_forms_that_do_not_count(tmp_path: Path) -> None:
    text = (
        'import os\nname = "dq"\n'
        'A = role() / "ops.yaml"\nB = role(name) / "ops.yaml"\nC = role("nope") / "ops.yaml"\n'
        'D = role("dq") / name\nE = role("dq") / "other.yaml"\nF = f"{role_rel("dq")}ops.yaml"\n'
        'print(role("dq") / "ops.yaml")\nassert role("dq") / "ops.yaml"\n'
        'def g():\n    raise ValueError(role("dq") / "ops.yaml")\n'
    )
    root = _repo(tmp_path, {}, {"scripts/m.py": text})
    assert _run(root) == ([], 1)
    assert leg.module_sites("def (\n", None, None) is None  # type: ignore[arg-type]


def test_a_folder_role_join_counts_in_a_keyword_and_under_another_import_name(tmp_path: Path) -> None:
    text = 'import os.path as osp\nlog.error(msg, path=role("dq") / "ops.yaml")\nX = osp.join(role("dq"), "ops.yaml")\n'
    failed, _ = _run(_repo(tmp_path, {}, {"scripts/m.py": text}))
    assert len(failed) == 1 and "2 sites" in failed[0]


def test_folder_role_join_to_own_role_counts(tmp_path: Path) -> None:
    root = _repo(tmp_path, {}, {"scripts/m.py": 'X = role("dq") / "ops.yaml"\n'})
    failed, _ = _run(root)
    assert len(failed) == 1 and "config/dq/ops.yaml" in failed[0]
