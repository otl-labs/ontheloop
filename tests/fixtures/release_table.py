"""Sample release classification tables for the tests that judge them (rec-5563, rec-6719)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.contracts import release_table as rt
from scripts.checks.contracts import validate_release_classification as check

RO, CE, RSD = "repository_only", "core_engine", "release_schema_defaults"
BUCKETS = {
    b: {"ships": "x", "meaning": "y"}
    for b in ("core_engine", "release_schema_defaults", "init_scaffold", "optional_profile", "repository_only")
}
EXACT = [".claude/commands/", ".claude/skills/", "docs/contracts/"]
BASES = {
    b: f"{b} meaning"
    for b in (
        "no_adopter_subject",
        "repository_instance_data",
        "dev_environment",
        "operator_deployment",
        "one_off",
        "upstream_release_qa",
    )
}
HOMES = {"settings": {"to": "s", "holds_settings": True}, "instance": {"to": "i", "holds_settings": False}}


def mk(dirs: dict, files: dict, pins: Any = None, exact: Any = None, **extra: Any) -> str:
    body: dict[str, Any] = {
        "buckets": BUCKETS,
        "row_grammar": "g",
        "exact_only": EXACT if exact is None else exact,
        "pins": pins or {"split_max": 0, "candidate_max": 0},
        "reason_bases": BASES,
        "directories": dirs,
        "files": files,
        "destinations": {"homes": HOMES, "paths": {}},
    }
    body.update(extra)
    return yaml.safe_dump(body, sort_keys=False)


def amended(*summaries: Any) -> list[dict[str, Any]]:
    return [{"date": "2026-01-01", "semantic_break": False, "change_class": "correction", "summary": s} for s in summaries]


def put(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def write_tables(root: Path, text: str, *, apart: bool = True) -> None:
    """Lay out one table text as the two files, or as the one file every version before the move has."""
    data: dict[str, Any] = yaml.safe_load(text)
    rows = {k: data.pop(k) for k in rt.ROW_KEYS} if apart else None
    put(root, rt.CONTRACT_REL, yaml.safe_dump(data, sort_keys=False))
    if rows is None:
        (root / rt.ROWS_REL).unlink(missing_ok=True)
    else:
        put(root, rt.ROWS_REL, yaml.safe_dump(rows, sort_keys=False))


def judge_with_git(root: Path, monkeypatch: pytest.MonkeyPatch, base: str, head: str, *, base_apart: bool) -> list[str]:
    """Commit the base, write the head over it, and run the check with git as its only source of the base."""

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    git("init", "-q")
    write_tables(root, base, apart=base_apart)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "base")
    write_tables(root, head)
    put(root, "homes.yaml", "current_homes: {s0: null}\n")
    monkeypatch.setattr(_common, "ROOT", root)
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: "HEAD")
    failed: list[str] = []
    check.validate_release_classification(failed, paths=["src/a.py", "tools/b.py"], current_homes_path=root / "homes.yaml")
    return failed
