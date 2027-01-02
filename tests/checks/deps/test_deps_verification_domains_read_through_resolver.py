"""The deps, verification and ci_guards checks read through the path resolver (rec-6025).

Plan: PLAN-deps-verification-checks-onto-resolver. The pin below quotes both role tables so the data-edge channel
selects this file on every diff of either.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts.checks import _testpaths
from scripts.checks.deps import affected_channels as ac
from scripts.checks.deps import affected_graph as ag
from scripts.checks.deps import affected_tests as at
from scripts.checks.deps import fast_tier_env as fte
from scripts.checks.deps import fast_tier_harness_support as support
from scripts.checks.deps import module_cost_table as mct
from scripts.checks.deps import selection_budget as sb
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.checks.verification import _implementation_merge as im
from scripts.checks.verification import validate_graduated_rerun as gr
from scripts.checks.verification import validate_known_red_shrinks as kr
from scripts.paths import ENV_VAR, PathRoleError, ProjectRootNotFound
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths
from tests.fixtures.project_root import fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[3]
DOMAINS = ("scripts/checks/deps/", "scripts/checks/verification/", "scripts/checks/ci_guards/")
SHIPPING_DOMAINS = ("scripts/checks/deps/", "scripts/checks/verification/")
NAMED_HEAD = {"scripts/checks/verification/validate_graduated_rerun.py": {"bin/venv-python"}}
ROLE_TABLES = ("packages/ontheloop-py/src/ontheloop/paths/roles.yaml", "ontheloop/paths/roles.yaml")


def _modules(domain: str) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", domain], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    )
    return [p for p in done.stdout.split() if p.endswith(".py")]


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, encoding="utf-8")


def _init_git(root: Path) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")


def _write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_deps_verification_and_ci_guards_hold_zero_roots() -> None:
    for domain in DOMAINS:
        modules = _modules(domain)
        assert modules, domain
        for module in modules:
            assert root_sites((REPO / module).read_text(encoding="utf-8"))[0] == [], module


def test_gated_sites_are_zero_but_the_named_head_residue() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    for domain in SHIPPING_DOMAINS:
        shipped = [m for m in _modules(domain) if _repo_paths._shipping_module(table, m)]
        assert shipped, domain
        for module in shipped:
            sites = _repo_paths.path_sites((REPO / module).read_text(encoding="utf-8"), index, table) or []
            literals = {s.literal for s in _repo_paths._gated(module, sites, rows)}
            assert literals <= NAMED_HEAD.get(module, set()), (module, literals)


def test_selection_follows_declared_testpaths(tmp_path: Path) -> None:
    declare_testpaths(tmp_path, "suite")
    declare_source_roots(tmp_path)
    _write(tmp_path, "suite/conftest.py")
    _write(tmp_path, "suite/helper.py", "VALUE = 1\n")
    _write(tmp_path, "suite/data.json", "{}\n")
    _write(
        tmp_path,
        "suite/test_a.py",
        'from suite.helper import VALUE\n\nNAME = "data.json"\n\ndef test_a():\n    assert VALUE\n',
    )
    forced = at.derive_affected_tests([("M", "suite/conftest.py")], repo_root=tmp_path)
    assert forced["manifest"]["full_suite_forced"] is True
    assert "suite/test_a.py" in forced["selected"]
    helper = at.derive_affected_tests([("M", "suite/helper.py")], repo_root=tmp_path)
    assert "suite/test_a.py" in helper["selected"]
    assert sb.count_test_modules(tmp_path) == 1
    data = at.derive_affected_tests([("M", "suite/data.json")], repo_root=tmp_path)
    assert data["manifest"]["provenance"]["suite/test_a.py"] == "data_edge"
    assert ac.is_extra_tree_py("suite/helper.py", ("suite",), ()) is False
    assert ac.is_extra_tree_py("tests/x.py", ("suite",), ()) is True
    (tmp_path / "pyproject.toml").unlink()
    declare_testpaths(tmp_path, "suite", "more")
    declare_source_roots(tmp_path)
    _write(tmp_path, "more/conftest.py")
    _write(tmp_path, "more/test_b.py", "def test_b():\n    assert True\n")
    both = at.derive_affected_tests([("M", "more/conftest.py")], repo_root=tmp_path)
    assert both["manifest"]["full_suite_forced"] is True
    assert {"suite/test_a.py", "more/test_b.py"} <= set(both["selected"])


def test_a_diff_that_narrows_testpaths_keeps_the_base_roots(tmp_path: Path) -> None:
    _init_git(tmp_path)
    declare_testpaths(tmp_path, "tests", "other")
    declare_source_roots(tmp_path)
    _write(tmp_path, "tests/test_a.py", "def test_a():\n    assert True\n")
    _write(tmp_path, "other/test_b.py", "def test_b():\n    assert True\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    (tmp_path / "pyproject.toml").unlink()
    declare_testpaths(tmp_path, "tests")
    declare_source_roots(tmp_path)
    entries = [("M", "pyproject.toml"), ("M", "other/test_b.py")]
    result = at.derive_affected_tests(entries, repo_root=tmp_path)
    assert "other/test_b.py" in result["selected"]
    assert not result["manifest"].get("fallback")
    _git(tmp_path, "update-ref", "-d", "refs/remotes/origin/main")
    fallback = at.derive_affected_tests(entries, repo_root=tmp_path)
    assert fallback["manifest"]["fallback"] is True
    assert "other/test_b.py" in fallback["selected"]


def test_undeclared_testpaths_falls_back_loudly_and_the_cli_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, "tests/test_x.py", "def test_x():\n    assert True\n")
    result = at.derive_affected_tests([("M", "tests/test_x.py")], repo_root=tmp_path)
    manifest = result["manifest"]
    assert manifest["fallback"] is True
    assert "testpaths" in manifest["fallback_reason"]
    assert manifest["full_suite_forced"] is False
    assert result["selected"] == ["tests/test_x.py"]
    assert sb.count_test_modules(tmp_path) == 0
    assert sb.main(["--root", str(tmp_path), "--paths", "tests/test_x.py"]) == 2
    assert "testpaths" in capsys.readouterr().out


def test_edited_test_re_matches_todays_pattern_on_every_tracked_path() -> None:
    import re

    oracle = re.compile(r"tests/.*test_[^/]+\.py$")
    pattern = ag.edited_test_re(("tests",))
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    ).stdout.split("\n")
    for path in filter(None, tracked):
        assert bool(pattern.match(path)) == bool(oracle.match(path)), path
    from scripts.dependency_graph import _file_to_module

    for path in filter(None, tracked):
        if not (path.startswith("tests/") and path.endswith(".py")):
            continue
        dotted = ag._dotted_name(path)
        if dotted is None:
            continue
        assert dotted == _file_to_module(REPO / path, REPO), path


def test_reexec_runs_from_the_project_root_with_the_project_pinned(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(fte, "ensure_env", lambda root: (Path("/e/bin/python"), "fp"))
    calls = MagicMock()
    monkeypatch.setattr(fte, "flush_and_exec", calls)
    fte.reexec_pre_if_needed(["validate", "--pre"], {"PATH": "/usr/bin"})
    _command, env, cwd = calls.call_args.args
    assert cwd == fixture_project
    assert env[ENV_VAR] == str(fixture_project)
    assert gr.head_root() == fixture_project
    seen: dict[str, object] = {}

    def fake_popen(cmd: list[str], **kwargs: object) -> MagicMock:
        seen.update(kwargs)
        proc = MagicMock()
        proc.communicate.return_value = ("", "")
        proc.returncode = 0
        return proc

    monkeypatch.setattr(gr.subprocess, "Popen", fake_popen)
    gr._run_child_with_stub({"check_id": "x"}, fixture_project, str(tmp_path))
    assert seen["cwd"] == str(fixture_project)
    assert seen["env"][ENV_VAR] == str(fixture_project)  # type: ignore[index]


def test_ensure_env_without_a_reachable_project_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(fte.FastTierEnvError):
        fte.ensure_env(tmp_path, cache_root=tmp_path / "cache")


def test_role_reads_resolve_under_fixture_project(
    fixture_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert support.requirement_rels() == ("requirements-fast.txt", "requirements-dev.txt")
    assert mct.table_relative_path() == "config/agent/fast_tier/module_costs.json"
    assert kr.known_red_rel() == "ontheloop/verification_registry/known_red.yaml"
    assert im._entries_prefix() == "ontheloop/verification_registry/entries/"
    with pytest.raises(support.HarnessError, match="requirements-fast.txt"):
        support.environment_fingerprint(fixture_project)
    for exc in (ProjectRootNotFound("x"), PathRoleError("y")):

        def boom(*_a: object, _exc: Exception = exc) -> str:
            raise _exc

        monkeypatch.setattr(mct, "table_relative_path", boom)
        _init_git(fixture_project)
        assert mct.read_at_base_ref(fixture_project).status == "unreadable"


def test_census_without_a_reachable_project_is_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    assert sb.count_test_modules() == 0


@pytest.mark.parametrize("table", ROLE_TABLES)
def test_path_roles_edit_selects_this_file(table: str) -> None:
    result = at.derive_affected_tests([("M", table)], repo_root=REPO)
    assert "tests/checks/deps/test_deps_verification_domains_read_through_resolver.py" in result["selected"]
    assert _testpaths.declared_test_roots(REPO).state == "declared"
