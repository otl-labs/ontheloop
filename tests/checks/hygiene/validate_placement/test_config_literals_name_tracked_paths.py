"""A config/ or ontheloop/ path named outside Python must be tracked or git-ignored (rec-6161)."""

import json
import subprocess
from pathlib import Path

import pytest

from scripts.checks.hygiene import validate_placement as placement
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project

_MOVED = "config/feature_flags.yaml"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run(tmp_path: Path, files: dict[str, str]) -> list[str]:
    """The registered check's findings over a real repository holding files, with one valid route."""
    router = {"routes": [{"topic": "flags", "targets": ["README.md"]}]}
    root = make_fixture_project(tmp_path)
    with use_project(root):
        for rel, text in {"README.md": "x\n", ".gitignore": "config/local.yaml\n", **files}.items():
            _write(root, rel, text)
        _write(root, "docs/contracts/file-router.yaml", json.dumps(router))
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=root, check=True)
        failed: list[str] = []
        placement.validate_placement(failed)
    return failed


@pytest.mark.parametrize(
    ("reader", "line"),
    [
        (
            "terraform/personal/flags.tf",
            'x = try(yamldecode(file("${path.module}/../../config/feature_flags.yaml"))["A"], "warn")',
        ),
        (".github/workflows/a.yml", "      - 'config/feature_flags.yaml'"),
        (".github/workflows/b.yml", "run: cat ${{ github.workspace }}/config/feature_flags.yaml"),
        (".github/actions/a/action.yml", "run: cat ./config/feature_flags.yaml"),
        (".github/CODEOWNERS", "/config/feature_flags.yaml @owner"),
        ("scripts/ci/a.sh", 'cat "$1/config/feature_flags.yaml"  # trailing'),
        ("scripts/ci/b.sh", 'cat "${ROOT}/config/feature_flags.yaml"'),
        ("bin/tool", 'cat "$(git rev-parse --show-toplevel)/config/feature_flags.yaml"'),
        ("scripts/ci/c.sh", 'cat "${ROOT:-.}/config/feature_flags.yaml"'),
        ("scripts/ci/d.sh", 'cat "${ROOT%/}/config/feature_flags.yaml"'),
        ("terraform/personal/local.tf", 'x = file("${local.repo_root}/config/feature_flags.yaml")'),
        (".github/workflows/c.yml", "run: cat ${{ env.GITHUB_WORKSPACE }}/config/feature_flags.yaml"),
        ("src/lambdas/a/manifest.yaml", "  - config/feature_flags.yaml"),
        (".pre-commit-config.yaml", "files: '^config/feature_flags\\.yaml$'"),
    ],
)
def test_reader_of_a_moved_config_file_fails(tmp_path: Path, reader: str, line: str) -> None:
    text = f"# one\n{line}\n"
    assert _run(tmp_path / "before", {reader: text, _MOVED: "A: 1\n"}) == []
    after = _run(tmp_path / "after", {reader: text, "ontheloop/feature_flags.yaml": "A: 1\n"})
    assert len(after) == 1
    assert f"{reader}:2 names config/feature_flags" in after[0]


@pytest.mark.parametrize(
    "line",
    [
        "# config/gone.yaml",
        '  description = "Read from config/gone.yaml."',
        "cat config/local.yaml",
        "cat /var/task/config/gone.yaml ~/.config/gone.yaml src/x/config/gone.yaml",
        "uses: some-org/ontheloop/gone@main",
        "ls config/ ontheloop/areas",
        "cat config/kept_*.yaml ontheloop/${AREA}/x.yaml",
        "See config/kept_one.yaml.",
        "cat config//./kept_one.yaml",
        "cat config/kept_%s.yaml",
        'file("${path.module}/config/gone.yaml")',
    ],
)
def test_mention_that_reads_no_missing_file_passes(tmp_path: Path, line: str) -> None:
    files = {"config/kept_one.yaml": "", "ontheloop/areas/x.yaml": "", "terraform/personal/a.tf": line + "\n"}
    assert _run(tmp_path, files) == []


@pytest.mark.parametrize("line", ["cat config/lost_*.yaml", "cat ontheloop/lost/${AREA}.yaml", "cat config/kept"])
def test_path_matching_no_tracked_file_fails(tmp_path: Path, line: str) -> None:
    failed = _run(tmp_path, {"config/kept_one.yaml": "", "ontheloop/a.yaml": "", "scripts/ci/a.sh": line + "\n"})
    assert len(failed) == 1
    assert "scripts/ci/a.sh:1 names" in failed[0]


def test_unreadable_reader_fails(tmp_path: Path) -> None:
    with use_project(make_fixture_project(tmp_path)):
        assert placement._untracked_config_paths({"scripts/ci/gone.sh"})[1][0].startswith("scripts/ci/gone.sh: could not read")


def test_live_readers_are_all_seen() -> None:
    """Dropping every config/ and ontheloop/ file from the snapshot turns each live reader red, so none is passed over."""
    tracked = placement._snapshot_tracked_paths()
    examined, findings = placement._untracked_config_paths(tracked)
    assert findings == []
    _, lost = placement._untracked_config_paths({t for t in tracked if not t.startswith(("config/", "ontheloop/"))})
    ignored = examined - len(lost)
    assert 0 <= ignored < 10
    readers = {f.split(":", 1)[0] for f in lost}
    assert {".github/CODEOWNERS", "terraform/personal/feature_flags.tf", "src/lambdas/data-pipeline/manifest.yaml"} <= readers
    assert any(r.startswith(".github/workflows/") for r in readers) and any(r.endswith(".sh") for r in readers)
