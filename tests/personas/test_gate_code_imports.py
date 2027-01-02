"""The gate's step and the merge gate load only the files posting_files.yaml lists for them (Decision 323 cl.3)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from ontheloop.paths import contracts, roles, roots
from scripts.ci import push_scope
from scripts.ops_portal import trailer_closure_gate
from scripts.personas import gate_check, github_client, run
from scripts.session import merge_checks, merge_overlap, session_trailer
from tests.fixtures import loaded_files
from tests.fixtures import merge_overlap_repos as fx

ROOT = Path(__file__).resolve().parents[2]
RUNNER = "scripts/personas/run.py"
HOOK, SHIM = ".claude/hooks/merge_gate.py", ".claude/hooks/merge_gate.sh"
# The rows the gate reads; Decision 323 cl.1 covers rows, not the file that holds them.
ROWS = {gate_check.CONFIG}
# Named here because a change to a module selects the tests that import it.
MODULES = (
    *(contracts, gate_check, github_client, merge_checks, merge_overlap, push_scope, roles, roots, run),
    *(session_trailer, trailer_closure_gate),
)


def _lists() -> dict[str, set[str]]:
    doc = yaml.safe_load((ROOT / "scripts/personas/posting_files.yaml").read_text(encoding="utf-8"))
    return {"gate": set(doc["steps"]["gate"]), "merge_gate": set(doc["merge_gate"])}


def _gate_run(tmp: Path, facts: dict) -> tuple[int, set[str], str]:
    (tmp / "prepared").mkdir()
    (tmp / "prepared/resolution.json").write_text(json.dumps({"head_sha": "a" * 40}))
    (tmp / "prepared/gate.json").write_text(json.dumps(facts))
    (tmp / "to-post.json").write_text(json.dumps({"app_id": None, "bodies": []}))
    env = {"PATH": os.environ["PATH"], "GITHUB_REPOSITORY": "o/r"}
    return loaded_files.watched(ROOT / RUNNER, ["gate"], root=ROOT, cwd=tmp, env=env, report=tmp / "report.json")


def _hook_run(tmp: Path) -> tuple[int, set[str], str]:
    f = fx.Fixture(tmp)
    head = f.branch_pr(1, "b.txt", "pr\n", name="pr1")
    project = tmp / "project"
    project.mkdir()
    fx.install_project(project)
    fx.git(project, "init", "-b", "main")
    fx.git(project, "remote", "add", "origin", f.origin_url)
    f.set_github_identity(project)
    env = {**os.environ, **fx._ENV, "CLAUDE_PROJECT_DIR": str(project)}
    return loaded_files.watched(
        project / HOOK,
        [],
        root=project,
        cwd=project,
        env=env,
        report=tmp / "report.json",
        stdin=fx.merge_payload(1, expectedHeadSha=head),
    )


def test_the_gate_code_loads_only_the_listed_files(tmp_path: Path) -> None:
    lists = _lists()
    reached = {
        "gate": loaded_files.closure([RUNNER], ["scripts.personas." + run.VERBS["gate"]]),
        "merge_gate": loaded_files.closure([HOOK]),
    }
    (tmp_path / "gate").mkdir()
    (tmp_path / "hook").mkdir()
    code, seen, said = _gate_run(tmp_path / "gate", {"routes": [], "changed": ["x.py"]})
    assert code == 0 and "gate=success" in said, said
    hook_code, hook_seen, hook_said = _hook_run(tmp_path / "hook")
    assert hook_code == 0, hook_said
    for name, opened in (("gate", seen), ("merge_gate", hook_seen)):
        code_files = {rel for rel in lists[name] if rel.endswith(".py")}
        assert reached[name] == code_files, name
        assert opened - ROWS <= lists[name], name
        assert lists[name] - code_files - {SHIM} <= opened, f"{name} lists a data file it does not read"


def test_every_listed_module_is_imported_here() -> None:
    named = {Path(str(m.__file__)).relative_to(ROOT).as_posix() for m in MODULES}
    listed = {rel for files in _lists().values() for rel in files if rel.endswith(".py") and not rel.endswith("__init__.py")}
    assert named == listed - {HOOK}


def test_a_relative_import_is_refused_in_either_form(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loaded_files, "ROOT", tmp_path)
    for statement in ("from . import other", "from .other import name"):
        (tmp_path / "start.py").write_text(statement + "\n")
        with pytest.raises(AssertionError, match="relative import"):
            loaded_files.closure(["start.py"])


def test_a_file_opened_by_bytes_or_relative_path_is_seen(tmp_path: Path) -> None:
    (tmp_path / "bytes.txt").write_text("x")
    (tmp_path / "relative.txt").write_text("x")
    runner = tmp_path / "runner.py"
    runner.write_text(f"open({str(tmp_path / 'bytes.txt').encode()!r}).close()\nopen('relative.txt').close()\n")
    code, seen, said = loaded_files.watched(runner, [], root=tmp_path, cwd=tmp_path, env={}, report=tmp_path / "report.json")
    assert code == 0 and {"bytes.txt", "relative.txt"} <= seen, said
