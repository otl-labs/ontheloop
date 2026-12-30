"""validate_vendor_cli_boundary: no file gains a gh, aws or docker command line outside an adapter (rec-5816)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks import _common
from scripts.checks.contracts import _port_registry, release_table
from scripts.checks.deps import _manifest
from scripts.checks.deps import vendor_cli_boundary as vcb
from scripts.paths import role_rel
from tests.fixtures.declared_testpaths import declare_testpaths

_BOUNDARY = """\
vendor_families: {aws: [boto3, botocore], llm: [litellm]}
family_adapters: {aws: [blobs.s3, tables.s3], llm: [persona.litellm]}
neutral_imports: {yaml: parsing}
"""
_PORTS = """\
ports:
  - {id: blobs, adapters: [{id: s3, status: implemented, location: src/blobs.py}]}
  - {id: tables, adapters: [{id: s3, status: implemented, location: src/tables/}]}
  - {id: persona, adapters: [{id: litellm, status: implemented, location: src/persona/}]}
"""
_AWS = 'run(["aws", "s3", "cp", source])\n'
_GH = 'run(["gh", "api", path])\n'
_FILES = {
    "docs/contracts/import-boundary.yaml": _BOUNDARY,
    "docs/contracts/ports.yaml": _PORTS,
    "scripts/legacy.py": f'{_AWS}{_GH}run(["gh", "run", "list"])\n',
    "scripts/clean.py": "X = 1\n",
    "src/blobs.py": "",
    "src/tables/__init__.py": "",
}


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "-q", "-b", "work")
        declare_testpaths(path, "tests")
        for rel, text in _FILES.items():
            self.write(rel, text)
        self.land()

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.path, capture_output=True, check=True)

    def land(self) -> None:
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "c")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def write(self, rel: str, text: str) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def check(self) -> list[str]:
        failed: list[str] = []
        vcb.validate_vendor_cli_boundary(failed, root=self.path)
        return failed


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", _common.FULL_TIER_PREV_ENV, _common.FULL_TIER_LAST_GREEN_ENV):
        monkeypatch.delenv(name, raising=False)
    return Repo(tmp_path)


def _one(failed: list[str], rel: str, vendor: str, count: int = 1) -> None:
    assert len(failed) == 1, failed
    assert f"{rel} gains {count} {vendor} call(s) outside an adapter" in failed[0]


def test_new_aws_cli_call_outside_adapter_fails(repo: Repo) -> None:
    assert repo.check() == []
    repo.write("scripts/clean.py", _AWS)
    _one(repo.check(), "scripts/clean.py", "aws")
    assert "(new here: aws s3 cp)" in repo.check()[0]
    repo.write("scripts/clean.py", "X = 1\n")
    repo.write(".claude/hooks/fresh.py", _AWS)
    _one(repo.check(), ".claude/hooks/fresh.py", "aws")


@pytest.mark.parametrize(
    ("text", "vendor"),
    [
        ('def f(args):\n    return _run(["gh", *args])\n', "gh"),
        ('cmd = ["docker"]\ncmd += extra\n', "docker"),
        ('run(["/usr/bin/docker", "ps"])\n', "docker"),
        ('DOCKER = "/usr/bin/docker"\nrun([DOCKER, "ps"])\n', "docker"),
        ('TOOL: str = "gh"\nrun([TOOL])\n', "gh"),
        ('TOOL = "docker"\nDOCKER = TOOL\nrun([DOCKER, "ps"])\n', "docker"),
        ('run([shutil.which("gh"), "api"])\n', "gh"),
        ('docker = tools.binary("docker")\nrun([docker, "ps"])\n', "docker"),
        ('import importlib\nimportlib.import_module("boto3.session")\n', "boto3"),
        ('__import__("litellm")\n', "litellm"),
        ('run([sys.executable, "-I", "-c", "import os; import boto3"])\n', "boto3"),
    ],
)
def test_each_spelling_of_a_call_is_counted(repo: Repo, text: str, vendor: str) -> None:
    repo.write("scripts/clean.py", text)
    _one(repo.check(), "scripts/clean.py", vendor)


@pytest.mark.parametrize(
    "text",
    [
        'CLOUDS = ("aws", "gcp")\n',
        'run(["git", "log", "aws"])\n',
        'NAMES = ["awslogs", "ghost"]\n',
        'import importlib\nimportlib.import_module("scripts.paths")\nimportlib.import_module(name)\n',
        'run(["bash", "-c", "import antigravity"])\n',
        '"""Run `gh api` by hand."""\nrun([])\nrun([GH, "api"])\n',
    ],
)
def test_what_is_no_vendor_call_passes(repo: Repo, text: str) -> None:
    repo.write("scripts/clean.py", text)
    assert repo.check() == []


def test_test_files_are_not_read(repo: Repo) -> None:
    repo.write("tests/test_x.py", _AWS)
    assert repo.check() == []


def test_a_file_keeps_its_count_and_a_removed_call_cannot_return(repo: Repo) -> None:
    repo.write("scripts/legacy.py", 'run(["aws", "sts"])\nrun(["gh", "pr", "view"])\nrun(["gh", "pr", "merge"])\n')
    assert repo.check() == []
    repo.write("scripts/legacy.py", 'run(["aws", "sts"])\nrun(["gh", "pr", "view"])\n')
    repo.land()
    repo.write("scripts/legacy.py", 'run(["aws", "sts"])\nrun(["gh", "pr", "view"])\nrun(["gh", "pr", "merge"])\n')
    _one(repo.check(), "scripts/legacy.py", "gh")


def test_a_moved_call_pays_once(repo: Repo) -> None:
    (repo.path / "scripts/legacy.py").unlink()
    repo.write("scripts/legacy/__init__.py", _AWS)
    repo.write("scripts/legacy/hub.py", f'{_GH}run(["gh", "run", "list"])\n')
    assert repo.check() == []
    repo.write("scripts/legacy/spare.py", _GH)
    _one(repo.check(), "scripts/legacy/spare.py", "gh")


def test_a_removed_call_never_buys_another_command(repo: Repo) -> None:
    repo.write("scripts/legacy.py", f"{_AWS}{_GH}")
    repo.write("scripts/clean.py", 'run(["gh", "pr", "merge"])\n')
    _one(repo.check(), "scripts/clean.py", "gh")
    repo.write("scripts/clean.py", 'run(["docker", "run", "list"])\n')
    _one(repo.check(), "scripts/clean.py", "docker")


def test_a_file_frees_no_more_calls_than_it_lost(repo: Repo) -> None:
    repo.write("scripts/legacy.py", f'{_AWS}run(["gh", "auth"])\n')
    repo.write("scripts/clean.py", f'{_GH}run(["gh", "run", "list"])\n')
    _one(repo.check(), "scripts/clean.py", "gh")


def test_the_message_counts_the_gain_and_lists_every_new_command(repo: Repo) -> None:
    repo.write("scripts/legacy.py", f'{_AWS}{_GH}run(["gh", "pr", "view"])\nrun(["gh", "pr", "diff"])\n')
    failed = repo.check()
    _one(failed, "scripts/legacy.py", "gh")
    assert "(new here: gh pr view; gh pr diff)" in failed[0]


def test_only_the_vendors_own_adapter_may_gain_a_call(repo: Repo) -> None:
    repo.write("src/blobs.py", f'{_AWS}__import__("botocore")\n')
    repo.write("src/tables/fresh.py", _AWS)
    assert repo.check() == []
    repo.write("src/blobs.py", _GH)
    _one(repo.check(), "src/blobs.py", "gh")
    repo.write("src/blobs.py", "")
    repo.write("src/persona/fresh.py", _AWS)
    _one(repo.check(), "src/persona/fresh.py", "aws")
    repo.write("src/persona/fresh.py", "")
    repo.write("src/tables_extra.py", _AWS)
    _one(repo.check(), "src/tables_extra.py", "aws")


def test_an_adapter_is_read_from_the_build_status_file(repo: Repo) -> None:
    ports = "ports:\n  - {id: blobs, adapters: [{id: s3}]}\n  - {id: tables, adapters: [{id: s3}]}\n"
    status = (
        "ports:\n"
        "  blobs: {adapters: {s3: {status: implemented, location: src/blobs.py}}, conformance_suite: {status: pending}}\n"
        "  tables: {adapters: {s3: {status: pending}}, conformance_suite: {status: pending}}\n"
        "coupling_findings: []\n"
    )
    repo.write("docs/contracts/ports.yaml", ports)
    boundary = (
        "vendor_families: {aws: [boto3]}\nfamily_adapters: {aws: [blobs.s3, tables.s3]}\nneutral_imports: {yaml: parsing}\n"
    )
    repo.write("docs/contracts/import-boundary.yaml", boundary)
    repo.write(role_rel(_port_registry.ROLE), status)
    repo.land()
    repo.write("src/blobs.py", _AWS)
    assert repo.check() == []
    repo.write("src/tables/fresh.py", _AWS)
    _one(repo.check(), "src/tables/fresh.py", "aws")


def test_an_adapter_registered_in_the_same_change_excuses_nothing(repo: Repo) -> None:
    repo.write("docs/contracts/ports.yaml", _PORTS.replace("src/blobs.py", "scripts/clean.py"))
    repo.write("scripts/clean.py", _AWS)
    _one(repo.check(), "scripts/clean.py", "aws")
    repo.write("scripts/clean.py", "X = 1\n")
    repo.land()
    repo.write("scripts/clean.py", _AWS)
    assert repo.check() == []


@pytest.mark.parametrize(
    ("rel", "text", "said"),
    [
        ("scripts/clean.py", 'run(["aws"\n', "this tree: scripts/clean.py does not parse"),
        ("docs/contracts/import-boundary.yaml", "vendor_families: [aws]\n", "this tree: docs/contracts/import-boundary.yaml"),
        ("docs/contracts/import-boundary.yaml", None, "this tree: docs/contracts/import-boundary.yaml (HEAD) is absent"),
        ("pyproject.toml", None, "this tree: TestRootsError"),
    ],
)
def test_an_unreadable_tree_fails(repo: Repo, rel: str, text: str | None, said: str) -> None:
    (repo.path / rel).unlink()
    if text is not None:
        repo.write(rel, text)
    failed = repo.check()
    assert len(failed) == 1 and said in failed[0]


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("docs/contracts/import-boundary.yaml", "vendor_families: [aws]\n"),
        ("docs/contracts/ports.yaml", "ports: none\n"),
        ("scripts/clean.py", 'run(["aws"\n'),
        ("scripts/clean.py", b'x = "aws \xff"\n'),
    ],
)
def test_an_unreadable_base_fails(repo: Repo, rel: str, text: str | bytes) -> None:
    good = (repo.path / rel).read_bytes()
    (repo.path / rel).write_bytes(text if isinstance(text, bytes) else text.encode())
    repo.land()
    (repo.path / rel).write_bytes(good)
    failed = repo.check()
    assert len(failed) == 1 and "the diff base: " in failed[0]


def test_no_diff_base_fails(repo: Repo) -> None:
    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    failed = repo.check()
    assert len(failed) == 1 and "the diff base: none resolves" in failed[0]


def test_a_batch_base_that_is_no_ancestor_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv(_common.FULL_TIER_PREV_ENV, "0" * 40)
    failed = repo.check()
    assert len(failed) == 1 and "the diff base: " in failed[0] and "not strict ancestors" in failed[0]


def test_a_folder_that_is_no_repository_fails(tmp_path: Path) -> None:
    declare_testpaths(tmp_path, "tests")
    failed: list[str] = []
    vcb.validate_vendor_cli_boundary(failed, root=tmp_path)
    assert len(failed) == 1 and "this tree: git ls-files exited" in failed[0]


def test_registered_ungated_in_both_tiers() -> None:
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_vendor_cli_boundary")
    assert entry.pre and entry.pre_globs is None and entry.full_segment == "full_after_lint"


def test_live_tree_calls_are_seen_and_the_check_never_ships(capsys: pytest.CaptureFixture[str]) -> None:
    assert vcb.main(["--list"]) == 0
    listed = capsys.readouterr().out.splitlines()
    assert any(row.startswith("scripts/session/merge_pr.py: gh ") for row in listed)
    row = release_table.load().resolve("scripts/checks/deps/vendor_cli_boundary.py")
    assert row is not None and row.bucket == "repository_only"
