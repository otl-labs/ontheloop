"""validate_range_legs: contract well-formedness, transitive census, never-shrink (rec-5987)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import networkx as nx
import pytest
import yaml

from scripts.checks import _common, registry
from scripts.checks._schema import Entry
from scripts.checks.contracts import release_table
from scripts.checks.deps import validate_pre_glob_closure as closure
from scripts.checks.deps import validate_range_legs as v
from scripts.checks.hygiene import _repo_paths
from tests.fixtures.declared_testpaths import declare_source_roots

_ROOT = Path(__file__).resolve().parents[3]
_MIN_BLOCK = {
    "enforced_by": "validate_range_legs",
    "per_commit": [],
    "union": [],
    "dynamic_loads": [],
    "residuals": [{"id": "r", "rec": "rec-1"}],
}


def _synth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    modules: dict[str, str],
    edges: list[tuple[str, str]],
    block: dict,
    checks: dict[str, str],
    base: tuple[list[str] | None, str | None] = (None, "note"),
) -> Path:
    for module, text in modules.items():
        path = tmp_path / (module.replace(".", "/") + ".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "docs" / "contracts").mkdir(parents=True)
    (tmp_path / "docs/contracts/full-tier-range.yaml").write_text(yaml.safe_dump({"range_legs": block}), encoding="utf-8")
    graph = nx.DiGraph()
    graph.add_nodes_from(modules)
    graph.add_edges_from(edges)
    monkeypatch.setattr(closure, "_closure_view", lambda root: graph)
    monkeypatch.setattr(
        registry,
        "_ALL_ENTRIES",
        {n: Entry(name=n, module=m, attr=n, full_segment="full_after_lint") for n, m in checks.items()},
    )
    monkeypatch.setattr(v, "_base_per_commit", lambda root: base)
    declare_source_roots(tmp_path)
    return tmp_path


def _block(**over: object) -> dict:
    return {**_MIN_BLOCK, **over}


def test_unclassified_diff_aware_check_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {
        "pkg.direct": "from scripts.checks import _common\n_common.get_status_aware_diff()\n",
        "pkg.aliased": "from scripts.checks._common import push_context_base as pcb\npcb()\n",
        "pkg.clean": "x = 1\n",
    }
    checks = {"c_direct": "pkg.direct", "c_aliased": "pkg.aliased", "c_clean": "pkg.clean"}
    root = _synth(tmp_path, monkeypatch, mods, [], _block(), checks)
    findings = v._audit(root)
    assert any("c_direct" in f and "neither" in f for f in findings)
    assert any("c_aliased" in f for f in findings)
    assert not any("c_clean" in f for f in findings)


def test_transitive_caller_must_be_classified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {
        "pkg.top": "import pkg.mid\n",
        "pkg.mid": "import pkg.leaf\n",
        "pkg.leaf": "def f():\n    return get_changed_files()\n",
    }
    root = _synth(
        tmp_path, monkeypatch, mods, [("pkg.top", "pkg.mid"), ("pkg.mid", "pkg.leaf")], _block(), {"c_top": "pkg.top"}
    )
    assert any("c_top" in f for f in v._audit(root))
    root = _synth(
        tmp_path / "ok",
        monkeypatch,
        mods,
        [("pkg.top", "pkg.mid"), ("pkg.mid", "pkg.leaf")],
        _block(union=["c_top"]),
        {"c_top": "pkg.top"},
    )
    assert v._audit(root) == []


def test_common_py_own_references_are_not_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {
        "scripts.checks._common": "def push_context_base():\n    return 'HEAD~1'\n",
        "pkg.c": "import scripts.checks._common\n",
    }
    root = _synth(tmp_path, monkeypatch, mods, [("pkg.c", "scripts.checks._common")], _block(), {"c": "pkg.c"})
    assert v._audit(root) == []


def test_own_base_derivation_is_flagged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {
        "a": "import subprocess\nsubprocess.run(['git', 'diff', 'HEAD~1', 'HEAD'])\n",
        "b": "import os\nos.environ.get('GITHUB_EVENT_BEFORE')\n",
    }
    root = _synth(tmp_path, monkeypatch, mods, [], _block(), {"ca": "a", "cb": "b"})
    findings = v._audit(root)
    assert any("ca" in f for f in findings) and any("cb" in f for f in findings)


def test_plan_reading_check_in_union_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {"pkg.p": "def f():\n    return resolve_declared_plans()\n"}
    root = _synth(tmp_path, monkeypatch, mods, [], _block(union=["cp"]), {"cp": "pkg.p"})
    assert any("cp" in f and "per_commit" in f for f in v._audit(root))
    root = _synth(tmp_path / "ok", monkeypatch, mods, [], _block(per_commit=["cp"]), {"cp": "pkg.p"})
    assert v._audit(root) == []


def test_dynamic_load_reaching_diff_base_must_be_classified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    loader = (
        "import importlib.util\nfrom scripts.checks import _common\n"
        "def load():\n    p = _common.ROOT / 'tools' / 'cov.py'\n    return importlib.util.spec_from_file_location('c', p)\n"
    )
    mods = {
        "pkg.load": loader,
        "tools.cov": "def f():\n    return get_status_aware_diff()\n",
        "pkg.git": "x = ['git', 'diff', 'HEAD~1', 'HEAD']\n'git'\n",
    }
    root = _synth(tmp_path, monkeypatch, mods, [], _block(), {"c_load": "pkg.load", "c_git": "pkg.git"})
    findings = v._audit(root)
    assert any("c_load" in f for f in findings) and any("c_git" in f for f in findings)
    undeclared = "import importlib\ndef f(n):\n    return importlib.import_module(n)\n"
    root = _synth(tmp_path / "u", monkeypatch, {"pkg.dyn": undeclared}, [], _block(), {"c_dyn": "pkg.dyn"})
    assert any("undeclared non-literal dynamic load in pkg.dyn" in f for f in v._audit(root))
    declared = _block(dynamic_loads=[{"module": "pkg.dyn", "target": "tools.cov", "basis": "walks it"}])
    mods2 = {"pkg.dyn": undeclared, "tools.cov": "def f():\n    return get_status_aware_diff()\n"}
    root = _synth(tmp_path / "d", monkeypatch, mods2, [], declared, {"c_dyn": "pkg.dyn"})
    assert any("c_dyn" in f and "neither" in f for f in v._audit(root))
    stale = _block(dynamic_loads=[{"module": "pkg.clean", "target": None, "basis": "x"}])
    root = _synth(tmp_path / "s", monkeypatch, {"pkg.clean": "x = 1\n"}, [], stale, {"c": "pkg.clean"})
    assert any("no longer matches" in f for f in v._audit(root))


def test_walk_check_skips_a_root_pushed_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both = "import importlib\nimportlib.import_module('tools.cov')\ndef f(n):\n    return importlib.import_module(n)\n"
    mods = {"pkg.both": both, "tools.cov": "def f():\n    return get_status_aware_diff()\n"}
    block = _block(dynamic_loads=[{"module": "pkg.both", "target": "tools.cov", "basis": "same target twice"}])
    root = _synth(tmp_path, monkeypatch, mods, [], block, {"c_both": "pkg.both"})
    queried: list[str] = []
    real = closure._closure_modules
    monkeypatch.setattr(closure, "_closure_modules", lambda view, module: queried.append(module) or real(view, module))
    aware, plan, undeclared = v._walk_check(closure._closure_view(root), "pkg.both", root, {"pkg.both": "tools.cov"})
    assert (aware, plan, undeclared) == (True, False, [])
    assert queried == ["pkg.both", "tools.cov"]


@pytest.mark.parametrize(
    "mutate,fragment",
    [
        (lambda b: b.update(per_commit="x"), "per_commit is not a list"),
        (lambda b: b.update(union=["a", "a"]), "union is not a list of unique"),
        (lambda b: b.update(enforced_by="other"), "enforced_by"),
        (lambda b: b.update(per_commit=["a"], union=["a"]), "both per_commit and union"),
        (lambda b: b.update(per_commit=["nope"]), "not a full-tier check"),
        (lambda b: b.update(residuals=[]), "residuals"),
        (lambda b: b.update(residuals=[{"id": "r"}]), "residuals"),
        (lambda b: b.update(residuals=[{"id": "r", "rec": "x"}, {"id": "r", "rec": "y"}]), "repeats an id"),
        (lambda b: b.update(dynamic_loads=[{"module": "m"}]), "dynamic_loads"),
        (lambda b: b.update(dynamic_loads=[{"module": "m", "target": None, "basis": "b"}] * 2), "repeats"),
    ],
)
def test_malformed_block_fails(mutate, fragment: str) -> None:
    block = _block()
    mutate(block)
    errors = v._check_block(block, {"a"})
    assert any(fragment in e for e in errors), errors


def test_missing_block_fails() -> None:
    assert v._check_block(None, set())


def test_per_commit_shrink_against_base_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {"pkg.p": "x = 1\n", "pkg.q": "x = 2\n"}
    checks = {"cp": "pkg.p", "cq": "pkg.q"}
    root = _synth(tmp_path, monkeypatch, mods, [], _block(per_commit=["cq"]), checks, base=(["cp", "cq"], None))
    assert v._audit(root) == ["per_commit dropped cp against the base"]
    root = _synth(tmp_path / "left", monkeypatch, mods, [], _block(per_commit=["cq"]), checks, base=(["cq", "gone"], None))
    assert v._audit(root) == []

    def malformed(_root: Path):
        raise ValueError("base range_legs block is present but malformed")

    monkeypatch.setattr(v, "_base_per_commit", malformed)
    assert any("never-shrink" in f for f in v._audit(root))


def _git_repo(tmp_path: Path, contract_at_base: str | None) -> tuple[Path, str]:
    repo = tmp_path / "gr"
    repo.mkdir(parents=True)

    def git(*a: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@e", "-c", "commit.gpgsign=false", *a],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    (repo / "docs/contracts").mkdir(parents=True)
    (repo / "README").write_text("x", encoding="utf-8")
    if contract_at_base is not None:
        (repo / "docs/contracts/full-tier-range.yaml").write_text(contract_at_base, encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    (repo / "README").write_text("y", encoding="utf-8")
    git("commit", "-qam", "next")
    return repo, base


def test_base_reads_pass_note_fail_and_unresolvable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _git_repo(tmp_path / "a", yaml.safe_dump({"range_legs": {"per_commit": ["x"]}}))
    monkeypatch.setattr(_common, "push_context_base", lambda root=None: base)
    assert v._base_per_commit(repo) == (["x"], None)
    repo, base = _git_repo(tmp_path / "b", yaml.safe_dump({"contract": {}}))
    monkeypatch.setattr(_common, "push_context_base", lambda root=None: base)
    names, note = v._base_per_commit(repo)
    assert names is None and "introducing change" in str(note)
    repo, base = _git_repo(tmp_path / "c", None)
    monkeypatch.setattr(_common, "push_context_base", lambda root=None: base)
    assert v._base_per_commit(repo)[0] is None
    repo, base = _git_repo(tmp_path / "d", yaml.safe_dump({"range_legs": {"per_commit": "bad"}}))
    monkeypatch.setattr(_common, "push_context_base", lambda root=None: base)
    with pytest.raises(ValueError, match="malformed"):
        v._base_per_commit(repo)
    monkeypatch.setattr(_common, "push_context_base", lambda root=None: "0" * 40)
    with pytest.raises(ValueError, match="does not resolve"):
        v._base_per_commit(repo)


def test_check_declares_on_every_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mods = {"pkg.p": "x = 1\n"}
    root = _synth(tmp_path, monkeypatch, mods, [], _block(per_commit=["cp"]), {"cp": "pkg.p"})
    monkeypatch.setattr(_common, "ROOT", root, raising=False)
    failed: list[str] = []
    with registry.outcome_scope("validate_range_legs"):
        v.validate_range_legs(failed)
    assert failed == [] and registry.pop_declaration().kind == "examined"  # type: ignore[union-attr]
    (root / "docs/contracts/full-tier-range.yaml").write_text(
        yaml.safe_dump({"range_legs": _block(per_commit=["nope"])}), encoding="utf-8"
    )
    with registry.outcome_scope("validate_range_legs"):
        v.validate_range_legs(failed)
    assert len(failed) == 1 and registry.pop_declaration().kind == "examined"  # type: ignore[union-attr]
    (root / "docs/contracts/full-tier-range.yaml").unlink()
    with registry.outcome_scope("validate_range_legs"):
        v.validate_range_legs(failed)
    assert len(failed) == 2 and registry.pop_declaration().kind == "skipped"  # type: ignore[union-attr]


def test_live_contract_classifies_every_diff_aware_check() -> None:
    failed: list[str] = []
    with registry.outcome_scope("validate_range_legs"):
        v.validate_range_legs(failed)
    assert failed == []
    block = yaml.safe_load((_ROOT / "docs/contracts/full-tier-range.yaml").read_text(encoding="utf-8"))["range_legs"]
    assert {"validate_scope_boundary", "validate_vp_replay", "validate_range_legs"} <= set(block["per_commit"])
    assert "validate_test_coverage" in block["union"] and "validate_full_tier_range" in block["union"]


def test_census_is_full_tier_only() -> None:
    entry = registry._ALL_ENTRIES["validate_range_legs"]
    assert not entry.pre and entry.pre_globs is None and entry.full_segment == "full_after_lint"
    assert "validate_range_legs" not in {step.name for step in registry.pre_sequence() if step.kind == "check"}
    assert "validate_range_legs" in {step.name for step in registry.full_sequence() if step.kind == "check"}


def test_leg_modules_repository_only_and_counter_clean() -> None:
    table = release_table.load(_ROOT / "docs/contracts/release-classification.yaml")
    for rel in (
        "scripts/checks/_range_legs.py",
        "scripts/checks/_range_leg_runner.py",
        "scripts/checks/deps/validate_range_legs.py",
    ):
        row = table.resolve(rel)
        assert row is not None and row.kind == "bucket" and row.bucket == "repository_only", rel
        assert not _repo_paths._shipping_module(table, rel), rel
    shipped = (_ROOT / "scripts/checks/validation_result.py").read_text(encoding="utf-8")
    assert "checks._range_legs" not in shipped and "/_range_legs" not in shipped and "_range_leg_runner" not in shipped


def test_scan_edges_deep_path_joinpath_and_syntax_error() -> None:
    broken = "HEAD~1\nx = (\n"
    assert v._scan(broken, "broken.py") == (False, False, set(), 0)

    joined = (
        "import importlib\nfrom pathlib import Path\nROOT = Path('.')\n"
        "p = ROOT.joinpath('scripts', 'mod.py')\nimportlib.util.spec_from_file_location('m', p)\n"
        "GITHUB_EVENT_BEFORE = 'origin/main'\n"
    )
    assert v._scan(joined, "joined.py")[2] == {"scripts.mod"}
    unresolved = joined.replace("'scripts', 'mod.py'", "name, 'mod.py'")
    assert v._scan(unresolved, "unresolved.py")[3] == 1

    chain = "ROOT = Path('.')\n" + "".join(f"a{i} = a{i + 1} / 'x'\n" for i in range(9)) + "a9 = ROOT\n"
    chain += "importlib.util.spec_from_file_location('m', a0)\nGITHUB_EVENT_BEFORE = 'origin/main'\n"
    assert v._scan(chain, "chain.py")[3] == 1


def test_module_facts_unreadable_file_is_empty(tmp_path: Path) -> None:
    assert v._module_facts("absent.py", str(tmp_path)) == (False, False, frozenset(), 0)


def test_declared_dynamic_target_already_in_the_closure_is_walked_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    undeclared = "import importlib\ndef f(n):\n    return importlib.import_module(n)\n"
    mods = {"pkg.dyn": undeclared, "tools.cov": "x = 1\n"}
    block = _block(dynamic_loads=[{"module": "pkg.dyn", "target": "tools.cov", "basis": "walks it"}])
    root = _synth(tmp_path, monkeypatch, mods, [("pkg.dyn", "tools.cov")], block, {"c_dyn": "pkg.dyn"})
    view = closure._closure_view(root)
    declared = {"pkg.dyn": "tools.cov"}
    assert v._walk_check(view, "pkg.dyn", root, declared) == (False, False, [])


def test_a_walk_reads_the_source_roots_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    edges = [("pkg.a", "pkg.b"), ("pkg.b", "pkg.c")]
    root = _synth(tmp_path, monkeypatch, {f"pkg.{n}": "" for n in "abc"}, edges, _block(), {})
    reads: list[Path] = []
    real = v.require_source_roots

    def counted(project_root: Path) -> object:
        reads.append(project_root)
        return real(project_root)

    monkeypatch.setattr(v, "require_source_roots", counted)
    monkeypatch.setattr(closure, "require_source_roots", counted)
    assert v._walk_check(closure._closure_view(root), "pkg.a", root, {}) == (False, False, [])
    assert reads == [root]
