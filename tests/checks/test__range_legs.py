"""Per-commit range legs on synthetic git repos (rec-5987)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest
import yaml

from scripts.checks import _common, _range_legs, registry

_REGISTRY = textwrap.dedent(
    """
    import contextlib, importlib
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class _Decl:
        kind: str
        count: int | None = None
        unit: str | None = None
        reason: str | None = None

    class Step:
        def __init__(self, name):
            self.name, self.kind = name, "check"

    _decl = None
    _detail = None

    def full_sequence():
        return [Step(n) for n in importlib.import_module("scripts.checks.impl").NAMES]

    def resolve(name):
        return getattr(importlib.import_module("scripts.checks.impl"), name)

    def examined(count, *, unit="items"):
        global _decl
        _decl = _Decl("examined", count, unit)

    def skipped(reason):
        global _decl
        _decl = _Decl("skipped", reason=reason)

    def failure_detail(items):
        global _detail
        _detail = list(items)

    @contextlib.contextmanager
    def outcome_scope(name, kind="check"):
        global _decl, _detail
        _decl = _detail = None
        yield

    def pop_declaration():
        global _decl
        d, _decl = _decl, None
        return d

    def pop_failure_detail():
        global _detail
        d, _detail = _detail, None
        return d
    """
)

_IMPL = textwrap.dedent(
    """
    import os, subprocess
    from pathlib import Path
    from scripts.checks import registry

    NAMES = ["chk"]

    def chk(failed):
        if (Path(os.environ["OTL_PROJECT_ROOT"]) / "flag.txt").read_text().strip() == "bad":
            failed.append("bad flag")
        registry.examined(1, unit="files")
    """
)


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _commit(repo: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "HEAD")


def _contract(names: list[str]) -> str:
    return yaml.safe_dump({"range_legs": {"per_commit": names, "union": [], "enforced_by": "validate_range_legs"}})


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    base = _commit(
        repo,
        {
            "scripts/__init__.py": "",
            "scripts/checks/__init__.py": "",
            "scripts/checks/registry.py": _REGISTRY,
            "scripts/checks/impl.py": _IMPL,
            "flag.txt": "ok",
            "docs/contracts/full-tier-range.yaml": _contract(["chk"]),
        },
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv(_common.FULL_TIER_PREV_ENV, base)
    monkeypatch.setattr(_common, "ROOT", repo, raising=False)
    monkeypatch.setattr(_range_legs, "_RUN", None)
    return repo, base


def _run(name: str, fn=lambda failed: None) -> tuple[list[str], object, list[str] | None]:
    failed: list[str] = []
    with registry.outcome_scope(name):
        _range_legs.wrap(name, fn)(failed)
    return failed, registry.pop_declaration(), registry.pop_failure_detail()


def test_one_commit_range_is_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    _commit(repo, {"flag.txt": "bad"})

    def own(failed: list[str]) -> None:
        failed.append("own")

    assert _range_legs.wrap("chk", own) is own
    monkeypatch.delenv(_common.FULL_TIER_PREV_ENV)
    assert _range_legs.range_pairs(repo) is None


def test_three_commit_legs_use_each_commits_own_code_and_label(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    c1 = _commit(repo, {"flag.txt": "bad"})
    c2 = _commit(repo, {"flag.txt": "ok"})
    c3 = _commit(repo, {"scripts/checks/impl.py": _IMPL.replace('== "bad"', '!= "never"')})
    assert [c for _p, c in _range_legs.range_pairs(repo) or []] == [c1, c2, c3]
    failed, _decl, _detail = _run("chk")
    assert failed == [f"[range leg {c1[:8]}] bad flag", f"[range leg {c3[:8]}] bad flag"]


def test_declaration_composes_over_legs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    mixed = textwrap.dedent(
        """
        import os
        from pathlib import Path
        from scripts.checks import registry

        NAMES = ["chk"]

        def chk(failed):
            text = (Path(os.environ["OTL_PROJECT_ROOT"]) / "flag.txt").read_text().strip()
            if text == "skip":
                registry.skipped("no input")
                return
            registry.examined(int(text), unit="files")
            registry.failure_detail([f"detail-{text}"])
        """
    )
    _commit(repo, {"scripts/checks/impl.py": mixed, "flag.txt": "2"})
    c2 = _commit(repo, {"flag.txt": "skip"})
    _commit(repo, {"flag.txt": "3"})
    failed, decl, detail = _run("chk")
    assert failed == []
    assert (decl.kind, decl.count, decl.unit) == ("examined", 5, "files")
    assert [d.split("] ")[1] for d in detail or []] == ["detail-2", "detail-3"]
    assert f"{c2[:8]} (no input)" in capsys.readouterr().out


def test_all_legs_skipped_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    skip = _IMPL.replace('registry.examined(1, unit="files")', 'registry.skipped("nothing")')
    _commit(repo, {"scripts/checks/impl.py": skip})
    _commit(repo, {"flag.txt": "ok2"})
    failed, decl, _detail = _run("chk")
    assert failed == [] and decl.kind == "skipped" and decl.reason == "nothing"


def test_fail_closed_on_malformed_contract_and_leg_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    _commit(repo, {"flag.txt": "a"})
    c2 = _commit(repo, {"flag.txt": "b"})
    runners = tmp_path / "runners"
    runners.mkdir()

    def run_with(runner_body: str | None) -> list[str]:
        monkeypatch.setattr(_range_legs, "_RUN", None)
        if runner_body is not None:
            runner = runners / "_range_leg_runner.py"
            runner.write_text(runner_body, encoding="utf-8")
            monkeypatch.setattr(_range_legs, "_RUNNER", runner)
        return _run("chk")[0]

    (repo / "docs/contracts/full-tier-range.yaml").write_text("range_legs: {}\n", encoding="utf-8")
    assert any("range_legs block unreadable" in label for label in _run("chk", lambda f: None)[0])
    (repo / "docs/contracts/full-tier-range.yaml").unlink()
    assert any("range_legs block unreadable" in label for label in _run("chk", lambda f: None)[0])
    (repo / "docs/contracts/full-tier-range.yaml").write_text(_contract(["chk"]), encoding="utf-8")

    crash = "import sys\nsys.exit(3)\n"
    garbage = "import sys\nopen(sys.argv[2], 'w').write('not json')\n"
    missing = "import sys\nopen(sys.argv[2], 'w').write('{}')\n"
    bad_item = '{"chk": {"failed": "x", "declaration": None, "failure_detail": None}}'
    illtyped = f"import sys, json\nopen(sys.argv[2], 'w').write(json.dumps({bad_item}))\n"
    for body, reason in (
        (crash, "runner exited 3"),
        (garbage, "JSONDecodeError"),
        (missing, "missing or ill-typed"),
        (illtyped, "ill-typed"),
    ):
        labels = run_with(body)
        assert len(labels) == 2 and all("setup failed" in label and reason in label for label in labels), (reason, labels)
    monkeypatch.setattr(_range_legs, "LEG_TIMEOUT_S", 1)
    labels = run_with("import time\ntime.sleep(30)\n")
    assert len(labels) == 2 and all("timed out" in label for label in labels)
    monkeypatch.setattr(_range_legs, "LEG_TIMEOUT_S", 900)

    def refuse(*_a: object, **_k: object) -> Path:
        raise _range_legs.LegSetupError("clone failed")

    monkeypatch.setattr(_range_legs, "_prepare_leg_tree", refuse)
    labels = run_with(None)
    assert labels[-1] == f"[range leg {c2[:8]}] setup failed: clone failed" and len(labels) == 2


def test_check_added_later_in_batch_is_skipped_on_earlier_legs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    (repo / "docs/contracts/full-tier-range.yaml").write_text(_contract(["chk", "newchk"]), encoding="utf-8")
    _git(repo, "commit", "-qam", "contract")
    monkeypatch.setenv(_common.FULL_TIER_PREV_ENV, _git(repo, "rev-parse", "HEAD"))
    c1 = _commit(repo, {"flag.txt": "x"})
    added = _IMPL.replace('NAMES = ["chk"]', 'NAMES = ["chk", "newchk"]') + "\ndef newchk(failed):\n    registry.examined(1)\n"
    c2 = _commit(repo, {"scripts/checks/impl.py": added})
    failed, decl, _d = _run("newchk")
    assert failed == [] and decl.kind == "examined" and decl.count == 1
    assert f"{c1[:8]} (not registered at {c1[:8]})" in capsys.readouterr().out
    assert c2


def test_leg_sees_origin_main_as_its_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    probe = textwrap.dedent(
        """
        import os, subprocess
        from pathlib import Path
        from scripts.checks import registry

        NAMES = ["chk"]

        def _git(*a):
            root = os.environ["OTL_PROJECT_ROOT"]
            return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True).stdout.strip()

        def chk(failed):
            if _git("rev-parse", "origin/main") != _git("rev-parse", "HEAD"):
                failed.append("origin/main is not the leg commit")
            if _git("rev-parse", "origin/HEAD") != _git("rev-parse", "HEAD"):
                failed.append("origin/HEAD is not the leg commit")
            shard = Path(os.environ["OTL_PROJECT_ROOT"]) / "shard.txt"
            if shard.read_text() != _git("show", "origin/main:shard.txt"):
                failed.append("shard differs from origin/main")
            registry.examined(1)
        """
    )
    _commit(repo, {"scripts/checks/impl.py": probe, "shard.txt": "one"})
    _commit(repo, {"unrelated.txt": "u"})
    _commit(repo, {"shard.txt": "two"})
    before = _git(repo, "rev-parse", "refs/heads/main")
    failed, _decl, _d = _run("chk")
    assert failed == []
    assert _git(repo, "rev-parse", "refs/heads/main") == before


def test_leg_restores_env_and_project_after_raise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    raising = _IMPL.replace('failed.append("bad flag")', "raise RuntimeError('boom')").replace('== "bad"', '!= "never"')
    _commit(repo, {"scripts/checks/impl.py": raising})
    _commit(repo, {"flag.txt": "again"})
    env_before = dict(os.environ)
    root_before = _common.ROOT
    failed, _decl, _d = _run("chk")
    assert len(failed) == 2 and all("raised: RuntimeError: boom" in label for label in failed)
    assert dict(os.environ) == env_before and _common.ROOT == root_before


def test_fresh_leg_tree_is_clean_with_venv_symlinked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    (repo / ".venv").mkdir()
    (repo / ".venv" / "marker").write_text("v", encoding="utf-8")
    (repo / ".gitignore").write_text(".venv\n", encoding="utf-8")
    commit = _commit(repo, {"x": "1"})
    tree = _range_legs._prepare_leg_tree(repo, commit, tmp_path / "leg")
    try:
        assert (tree / ".venv").is_symlink()
        assert _git(tree, "status", "--porcelain") == ""
        assert _git(tree, "rev-parse", "HEAD") == commit
        assert _git(tree, "remote", "get-url", "origin") != str(repo)
    finally:
        _range_legs._teardown(tree)
    assert (repo / ".venv" / "marker").read_text() == "v" and not tree.exists() and base


def test_unclean_leg_tree_is_a_setup_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    commit = _commit(repo, {"x": "1"})
    real = _range_legs._git

    def dirty(args: list[str], cwd: Path):
        if args[:1] == ["status"]:
            return subprocess.CompletedProcess(args, 0, stdout="?? stray\n", stderr="")
        return real(args, cwd)

    monkeypatch.setattr(_range_legs, "_git", dirty)
    with pytest.raises(_range_legs.LegSetupError, match="not clean"):
        _range_legs._prepare_leg_tree(repo, commit, tmp_path / "leg2")
    assert sys.executable


def test_range_pairs_and_setup_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    c1 = _commit(repo, {"flag.txt": "a"})
    _commit(repo, {"flag.txt": "b"})

    monkeypatch.setattr(_common, "push_context_base", lambda _root: None)
    assert _range_legs.range_pairs(repo) is None
    monkeypatch.setattr(_common, "push_context_base", lambda _root: "0" * 40)
    with pytest.raises(_range_legs.LegSetupError, match="rev-list failed"):
        _range_legs.range_pairs(repo)

    monkeypatch.setattr(_common, "push_context_base", lambda _root: base)
    real = _range_legs._git

    def no_parent(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if args[0] == "rev-parse":
            return subprocess.CompletedProcess(args, 1, "", "boom")
        return real(args, cwd)

    monkeypatch.setattr(_range_legs, "_git", no_parent)
    with pytest.raises(_range_legs.LegSetupError, match="has no first parent"):
        _range_legs.range_pairs(repo)
    monkeypatch.setattr(_range_legs, "_git", real)

    (repo / "docs/contracts/full-tier-range.yaml").write_text("range_legs: {per_commit: x}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a list of strings"):
        _range_legs._read_per_commit(repo)

    with pytest.raises(_range_legs.LegSetupError, match="clone failed"):
        _range_legs._prepare_leg_tree(tmp_path, c1, tmp_path / "dest-a")
    with pytest.raises(_range_legs.LegSetupError, match="git checkout failed"):
        _range_legs._prepare_leg_tree(repo, "0" * 40, tmp_path / "dest-b")


def test_validated_rejects_non_object_and_setup_error() -> None:
    with pytest.raises(_range_legs.LegSetupError, match="not an object"):
        _range_legs._validated("[]", ["chk"])
    with pytest.raises(_range_legs.LegSetupError, match="boom"):
        _range_legs._validated('{"__setup_error__": "boom"}', ["chk"])


def test_run_is_cached_deadline_marks_legs_and_reset_clears(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    _commit(repo, {"flag.txt": "a"})
    c2 = _commit(repo, {"flag.txt": "b"})
    pairs = _range_legs.range_pairs(repo)
    assert pairs is not None
    monkeypatch.setattr(_range_legs, "RUN_DEADLINE_S", -1)
    run = _range_legs._ensure_run(repo, pairs, ["chk"])
    assert run.results[c2] == "leg run deadline of 40 min exceeded"
    assert _range_legs._ensure_run(repo, pairs, ["chk"]) is run
    _range_legs.reset()
    assert _range_legs._RUN is None


def test_legs_run_three_at_once_and_keep_each_commits_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    meet = threading.Barrier(3, timeout=10)

    def leg(_root: Path, parent: str, commit: str, _names: list[str], _timeout: float) -> dict[str, str]:
        meet.wait()
        if commit == "c4":
            raise _range_legs.LegSetupError("no tree")
        return {"chk": f"{parent}->{commit}"}

    monkeypatch.setattr(_range_legs, "_run_leg", leg)
    monkeypatch.setattr(_range_legs, "_RUN", None)
    pairs = [(f"c{i}", f"c{i + 1}") for i in range(6)]
    run = _range_legs._ensure_run(tmp_path, pairs, ["chk"])
    assert run.pairs == pairs and list(run.results) == [commit for _parent, commit in pairs]
    assert run.results == {c: "no tree" if c == "c4" else {"chk": f"{p}->{c}"} for p, c in pairs}


def test_wrap_fails_closed_on_unreadable_range_and_passes_unlisted_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _base = _repo(tmp_path, monkeypatch)
    _commit(repo, {"flag.txt": "a"})
    _commit(repo, {"flag.txt": "b"})
    real_pairs = _range_legs.range_pairs

    def boom(_root: Path) -> None:
        raise _range_legs.LegSetupError("nope")

    calls: list[int] = []
    monkeypatch.setattr(_range_legs, "range_pairs", boom)
    failed: list[str] = []
    _range_legs.wrap("chk", lambda f: calls.append(1))(failed)
    assert calls == [1] and failed == ["[range legs] range unreadable: nope"]

    monkeypatch.setattr(_range_legs, "range_pairs", real_pairs)
    inner = lambda f: None  # noqa: E731
    assert _range_legs.wrap("not-listed", inner) is inner
