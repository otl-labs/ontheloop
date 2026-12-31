"""Mirror test for scripts/checks/contracts/validate_release_classification.py (rec-5563)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.checks import _common, registry
from scripts.checks.contracts import _structural_assumptions
from scripts.checks.contracts import validate_release_classification as mod
from tests.fixtures.release_table import BUCKETS, CE, HOMES, RO, RSD, amended, judge_with_git, mk

OK_REASON = {RO: "operator_deployment", "why": "x"}


def split(parts: list[str], rec: str = "rec-1") -> dict[str, Any]:
    return {"split": parts, "rec": rec}


def run(tmp_path: Path, text: str, paths: list[str], base_text: str | None = None, **kw: Any) -> list[str]:
    contract = tmp_path / "c.yaml"
    contract.write_text(text, encoding="utf-8")
    failed: list[str] = []
    if "current_homes_path" not in kw:
        cfg = tmp_path / "pc.yaml"
        cfg.write_text("current_homes: {s0: null}\n", encoding="utf-8")
        kw["current_homes_path"] = cfg
    mod.validate_release_classification(failed, contract_path=contract, paths=paths, base_text=base_text, **kw)
    return failed


def reasoned(rows: dict[str, Any], **extra: Any) -> str:
    """A table with one overriding file and one overriding directory, whose rows are bare unless `rows` replaces them."""
    d = {"src/": CE, "src/data/": RO} | {k: v for k, v in rows.items() if k.endswith("/")}
    f = {"src/a.py": RO} | {k: v for k, v in rows.items() if not k.endswith("/")}
    return mk(d, f, **extra)


PATHS = ["src/a.py", "src/data/x.py"]
BOTH = {"src/a.py": OK_REASON, "src/data/": OK_REASON}


@pytest.fixture(autouse=True)
def no_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: None)


def cached_paths() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached"], capture_output=True, check=True, cwd=_common.ROOT)
    return [p for p in out.stdout.decode().split("\0") if p]


def test_unclassified_contract_fails(tmp_path: Path) -> None:
    text = mk({"docs/": RO}, {})
    failed = run(tmp_path, text, ["docs/contracts/new.yaml"])
    assert len(failed) == 1 and "docs/contracts/new.yaml" in failed[0] and "exact_only" in failed[0]


def test_a_shipping_contract_that_names_a_rec_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    contract = tmp_path / "docs" / "contracts" / "a.yaml"
    contract.parent.mkdir(parents=True)
    names = "frozen_identifiers: {families: [{family: acme-*}]}\n"
    (contract.parent / "public-identity.yaml").write_text(names, encoding="utf-8")
    monkeypatch.setattr(mod.shipped_contract, "contract", lambda name, paths=None: contract.parent / name)
    text = mk({"docs/": RO}, {"docs/contracts/a.yaml": RSD})
    contract.write_text("contract: {id: a}\nnote: owned by rec-12\n", encoding="utf-8")
    failed = run(tmp_path, text, ["docs/contracts/a.yaml"])
    assert len(failed) == 1 and "ships: a.yaml: note names a recommendation (rec-12)" in failed[0]
    contract.write_text("contract: {id: a}\n# owned by rec-12\nnote: open\n", encoding="utf-8")
    assert run(tmp_path, text, ["docs/contracts/a.yaml"]) == []


def test_directory_default_covers_new_file(tmp_path: Path) -> None:
    assert run(tmp_path, mk({"docs/": RO}, {}), ["docs/a.md"]) == []
    declaration = registry.pop_declaration()
    assert declaration is not None and declaration.kind == "examined" and declaration.count == 1


def test_exact_path_overrides_directory_default(tmp_path: Path) -> None:
    text = mk({"docs/": RO}, {"docs/a.md": CE})
    assert run(tmp_path, text, ["docs/a.md", "docs/b.md"]) == []


def test_deepest_directory_wins(tmp_path: Path) -> None:
    text = mk({"docs/": RO, "docs/x/": CE}, {})
    assert run(tmp_path, text, ["docs/x/a.md"]) == []
    from scripts.checks.contracts import release_table

    table = release_table.loads(text)
    assert table.resolve("docs/x/a.md").bucket == CE


def test_exact_only_directory_ignores_parent_default(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({".claude/": RO}, {}), [".claude/skills/x/SKILL.md"])
    assert len(failed) == 1 and ".claude/skills/x/SKILL.md" in failed[0]


def test_stale_file_row_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": RO}, {"docs/gone.md": CE}), ["docs/a.md"])
    assert len(failed) == 1 and "stale" in failed[0] and "docs/gone.md" in failed[0]


def test_stale_directory_row_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": RO, "nope/": CE}, {}), ["docs/a.md"])
    assert len(failed) == 1 and "nope/" in failed[0]


def test_directory_row_under_exact_only_fails(tmp_path: Path) -> None:
    text = mk({"docs/": RO, "docs/contracts/sub/": CE}, {})
    failed = run(tmp_path, text, ["docs/contracts/sub/a.yaml"])
    assert any("docs/contracts/sub/" in f and "stale" in f for f in failed)


def test_redundant_override_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": RO}, {"docs/a.md": RO}), ["docs/a.md"])
    assert len(failed) == 1 and "redundant" in failed[0] and "docs/a.md" in failed[0]


def test_redundant_directory_row_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": RO, "docs/x/": RO}, {}), ["docs/x/a.md"])
    assert len(failed) == 1 and "redundant" in failed[0] and "docs/x/" in failed[0]


def test_split_row_needs_two_buckets_and_rec(tmp_path: Path) -> None:
    ok = mk({"docs/": RO}, {"docs/a.md": split([RSD, RO])}, pins={"split_max": 1, "candidate_max": 0})
    assert run(tmp_path, ok, ["docs/a.md"]) == []
    for bad in (
        split([RO]),
        split([RO, RO]),
        split([RO, "nope"]),
        split([RO, RSD]),
        split([RSD, RO], "5"),
        {"split": [RSD, RO]},
    ):
        text = mk({"docs/": RO}, {"docs/a.md": bad}, pins={"split_max": 1, "candidate_max": 0})
        failed = run(tmp_path, text, ["docs/a.md"])
        assert len(failed) == 1 and "docs/a.md" in failed[0], bad


def test_candidate_row_needs_shipping_bucket_and_rec(tmp_path: Path) -> None:
    pins = {"split_max": 0, "candidate_max": 1}
    ok = mk({"docs/": RO}, {"docs/a.md": {"candidate": CE, "rec": "rec-2"}}, pins=pins)
    assert run(tmp_path, ok, ["docs/a.md"]) == []
    for bad in (
        {"candidate": RO, "rec": "rec-2"},
        {"candidate": CE, "rec": "x"},
        {"candidate": CE, "rec": "rec-2", "extra": 1},
    ):
        failed = run(tmp_path, mk({"docs/": RO}, {"docs/a.md": bad}, pins=pins), ["docs/a.md"])
        assert len(failed) == 1 and "docs/a.md" in failed[0], bad


def test_unknown_bucket_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": "nope"}, {}), ["docs/a.md"])
    assert len(failed) == 1 and "unknown bucket" in failed[0]
    assert "must not end in /" in run(tmp_path, mk({"docs/": RO}, {"docs/a/": RO}), ["docs/a.md"])[0]
    assert "exact_only entry" in run(tmp_path, mk({"docs/": RO, ".claude/skills/": RO}, {}), ["docs/a.md"])[0]
    assert "lacks required" in run(tmp_path, mk({"docs/": RO}, {}, exact=[".claude/skills/"]), ["docs/a.md"])[0]
    assert "exact_only" in run(tmp_path, mk({"docs/": RO}, {}, exact="x"), ["docs/a.md"])[0]
    assert "missing" in run(tmp_path, yaml.safe_dump({"directories": {}, "files": {}, "buckets": BUCKETS}), [])[0]
    assert "missing key" in run(tmp_path, yaml.safe_dump({"directories": {}, "files": {}}), [])[0]
    odd = mk({"docs/": RO}, {}, buckets={"core_engine": {"ships": "x"}})
    assert "bucket" in run(tmp_path, odd, ["docs/a.md"])[0]
    assert "mapping" in run(tmp_path, mk({"docs/": RO}, {}, buckets="x"), ["docs/a.md"])[0]


def test_unsorted_rows_fail(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": RO, "bin/": RO}, {}), ["docs/a.md", "bin/b"])
    assert len(failed) == 1 and "sorted" in failed[0] and "directories" in failed[0]
    failed = run(tmp_path, mk({"docs/": RO}, {"docs/b.md": CE, "docs/a.md": CE}), ["docs/a.md", "docs/b.md"])
    assert len(failed) == 1 and "files" in failed[0]


def test_pins_must_equal_counts(tmp_path: Path) -> None:
    files = {"docs/a.md": split([RSD, RO]), "docs/b.md": {"candidate": CE, "rec": "rec-3"}}
    failed = run(tmp_path, mk({"docs/": RO}, files, pins={"split_max": 2, "candidate_max": 0}), ["docs/a.md", "docs/b.md"])
    assert len(failed) == 2 and "split_max" in failed[0] and "candidate_max" in failed[1]
    for pins in (
        {"split_max": True, "candidate_max": 0},
        {"split_max": -1, "candidate_max": 0},
        {"split_max": "1", "candidate_max": 0},
        {"split_max": 0},
    ):
        failed = run(tmp_path, mk({"docs/": RO}, {}, pins=pins), ["docs/a.md"])
        assert len(failed) == 1 and "pins" in failed[0], pins


def test_pin_raise_against_base_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = mk({"docs/": RO}, {"docs/a.md": split([RSD, RO], "rec-1")}, pins={"split_max": 1, "candidate_max": 0})
    paths = ["docs/a.md", "docs/b.md"]
    joined = mk(
        {"docs/": RO},
        {"docs/a.md": split([RSD, RO], "rec-1"), "docs/b.md": split([RSD, RO], "rec-1")},
        pins={"split_max": 2, "candidate_max": 0},
    )
    assert run(tmp_path, joined, paths, base_text=base) == []
    new_owner = mk(
        {"docs/": RO},
        {"docs/a.md": split([RSD, RO], "rec-1"), "docs/b.md": split([RSD, RO], "rec-9")},
        pins={"split_max": 2, "candidate_max": 0},
    )
    failed = run(tmp_path, new_owner, paths, base_text=base)
    assert len(failed) == 1 and "docs/b.md" in failed[0] and "rec-9" in failed[0]
    assert run(tmp_path, new_owner, paths, base_text=": : not yaml: [") == []
    no_pins = yaml.safe_dump({"directories": {}, "files": {}})
    assert run(tmp_path, new_owner, paths, base_text=no_pins) == []
    assert run(tmp_path, new_owner, paths, base_text="- a list") == []
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: "abc")
    monkeypatch.setattr(_common, "run", lambda cmd, **kw: SimpleNamespace(returncode=128, stdout=""))
    assert run(tmp_path, new_owner, paths) == []
    shown = {f"abc:{mod.release_table.CONTRACT_REL}": SimpleNamespace(returncode=0, stdout=base)}
    monkeypatch.setattr(_common, "run", lambda cmd, **kw: shown.get(cmd[-1], SimpleNamespace(returncode=128, stdout="")))
    assert len(run(tmp_path, new_owner, paths)) == 1


def test_malformed_contract_fails_without_raising(tmp_path: Path) -> None:
    failed: list[str] = []
    mod.validate_release_classification(failed, contract_path=tmp_path / "missing.yaml", paths=[])
    assert len(failed) == 1 and "missing.yaml" in failed[0]
    for text in (
        "a: [",
        "directories: {}\nfiles:\n  a: repository_only\n  a: core_engine\n",
        "- x\n",
        "exact_only: 3\n",
        "directories: {1: repository_only}\nfiles: {}\n",
        "directories: []\nfiles: {}\n",
    ):
        assert len(run(tmp_path, text, [])) == 1, text
    both = mk({"docs/": RO}, {"docs/a.md": {"split": [RSD, RO], "candidate": CE, "rec": "rec-1"}})
    assert len(run(tmp_path, both, ["docs/a.md"])) == 1

    def boom(root: Path | None = None) -> list[str]:
        raise ValueError("git ls-files failed")

    contract = tmp_path / "ok.yaml"
    contract.write_text(mk({"docs/": RO}, {}), encoding="utf-8")
    failed = []
    import scripts.checks.contracts.release_table as rt

    original = rt.tracked_paths
    rt.tracked_paths = boom  # type: ignore[assignment]
    try:
        mod.validate_release_classification(failed, contract_path=contract)
    finally:
        rt.tracked_paths = original
    assert len(failed) == 1 and "git ls-files" in failed[0]


def test_live_table_classifies_every_tracked_file() -> None:
    failed: list[str] = []
    mod.validate_release_classification(failed, paths=cached_paths())
    assert failed == []
    declaration = registry.pop_declaration()
    assert declaration is not None and declaration.kind == "examined" and declaration.count > 0


def test_session_probes_do_not_ship() -> None:
    probes = ["scripts/session/deployment_approval_probe.py", "scripts/session/workflow_dispatcher_probe.py"]
    table = mod.release_table.load()
    assert [table.resolve(p).bucket for p in probes] == [RO, RO]
    assert table.resolve("scripts/session/merge_step.py").bucket == CE
    excused = [row["location"] for row in _structural_assumptions.load_structural_assumptions()]
    assert excused and not set(probes) & set(excused)


def test_live_table_fails_on_new_unclassified_contract() -> None:
    failed: list[str] = []
    mod.validate_release_classification(failed, paths=[*cached_paths(), "docs/contracts/zz-probe.yaml"])
    assert len(failed) == 1 and "docs/contracts/zz-probe.yaml" in failed[0]


def test_manifest_entry_runs_on_every_pr() -> None:
    entry = registry._ALL_ENTRIES["validate_release_classification"]
    assert entry.pre is True and entry.pre_globs is None and entry.full_segment == "full_after_lint"


def test_override_without_reason_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, reasoned({}), PATHS)
    assert len(failed) == 1 and "src/a.py" in failed[0] and "src/data/" in failed[0] and "{repository_only:" in failed[0]
    assert run(tmp_path, reasoned(BOTH), PATHS) == []
    only_file = run(tmp_path, reasoned({"src/a.py": OK_REASON}), PATHS)
    assert len(only_file) == 1 and "src/data/" in only_file[0] and "src/a.py" not in only_file[0]


def test_orphan_reason_fails(tmp_path: Path) -> None:
    no_parent = mk({"docs/": RO}, {"a.md": OK_REASON})
    failed = run(tmp_path, no_parent, ["a.md", "docs/b.md"])
    assert len(failed) == 1 and "a.md" in failed[0] and "no repository_only override" in failed[0]
    under_exact_only = mk({"docs/": RO}, {"docs/contracts/a.yaml": OK_REASON})
    failed = run(tmp_path, under_exact_only, ["docs/contracts/a.yaml", "docs/b.md"])
    assert len(failed) == 1 and "docs/contracts/a.yaml" in failed[0] and "no repository_only override" in failed[0]
    failed = run(tmp_path, reasoned({**BOTH, "src/ghost.py": OK_REASON}), PATHS)
    assert len(failed) == 1 and "src/ghost.py" in failed[0] and "stale" in failed[0]
    split_row = mk({"src/": CE}, {"src/a.py": split([CE, RO])}, pins={"split_max": 1, "candidate_max": 0})
    assert run(tmp_path, split_row, ["src/a.py"]) == []


def test_reasoned_row_equal_to_its_default_is_redundant(tmp_path: Path) -> None:
    failed = run(tmp_path, mk({"docs/": RO}, {"docs/a.md": OK_REASON}), ["docs/a.md"])
    assert any("redundant" in f and "docs/a.md" in f for f in failed)


def test_retired_reasons_key_fails(tmp_path: Path) -> None:
    for old in ({}, None, [], {"src/a.py": {"basis": "one_off", "why": "x"}}, {3: OK_REASON}):
        assert "top-level reasons is retired" in one_shape_failure(tmp_path, BOTH, reasons=old), old


def test_base_in_the_retired_shape_keeps_both_base_legs(tmp_path: Path) -> None:
    dirs = {"config/": RO, "src/": CE, "src/data/": RO}
    old_reasons = {k: {"basis": "operator_deployment", "why": "x"} for k in BOTH}
    stays = {"homes": SH, "paths": {"stays": ["config/a.yaml"]}}
    base = mk(dirs, {"src/a.py": RO}, reasons=old_reasons, destinations=stays)
    head = mk(
        {**dirs, "src/data/": OK_REASON},
        {"src/a.py": OK_REASON, "src/b.py": split([CE, RO], "rec-9")},
        pins={"split_max": 1, "candidate_max": 0},
        destinations={"homes": SH, "paths": {"instance": ["config/b.yaml"], "stays": ["config/a.yaml"]}},
    )
    failed = run(tmp_path, head, [*PATHS, "src/b.py", "config/a.yaml", "config/b.yaml"], base_text=base)
    assert len(failed) == 2
    assert any("rose from 0 at the base to 1" in f for f in failed) and any("src/b.py" in f and "rec-9" in f for f in failed)


def one_shape_failure(tmp_path: Path, rows: Any, **extra: Any) -> str:
    failed = run(tmp_path, reasoned(rows, **extra), PATHS)
    assert len(failed) == 1 and "shape" in failed[0], (rows, extra, failed)
    return failed[0]


def test_reason_shape_is_checked(tmp_path: Path) -> None:
    def entry(**kw: Any) -> dict:
        return {"src/a.py": {**OK_REASON, **kw}, "src/data/": OK_REASON}

    cases = [
        (entry(**{RO: "nope"}), "basis"),
        (entry(**{RO: ["operator_deployment"]}), "basis"),
        (entry(why=""), "why"),
        (entry(why="x" * 121), "why"),
        (entry(why=3), "why"),
        (entry(why="a\nb"), "why"),
        (entry(extra=1), "exactly"),
        ({"src/a.py": {RO: "one_off"}, "src/data/": OK_REASON}, "exactly"),
        ({"src/a.py": "text", "src/data/": OK_REASON}, "unknown bucket"),
        (entry(until="rec-1"), "until"),
        (entry(until={"tier_item": ""}), "non-empty"),
        (entry(until={"rec": "rec-1", "tier_item": "T1"}), "until"),
    ]
    for rows, word in cases:
        assert word in one_shape_failure(tmp_path, rows), rows
    assert run(tmp_path, reasoned(entry(why="x" * 120)), PATHS) == []
    assert "reason_bases" in one_shape_failure(tmp_path, BOTH, reason_bases={})
    assert "reason_bases" in one_shape_failure(tmp_path, BOTH, reason_bases={3: "x"})
    assert "reason_bases" in one_shape_failure(tmp_path, BOTH, reason_bases={"one_off": ""})
    assert "reason_bases" in one_shape_failure(tmp_path, BOTH, reason_bases=None)


def test_until_forms(tmp_path: Path) -> None:
    roadmap, archive, audit = tmp_path / "r.yaml", tmp_path / "a.yaml", tmp_path / "audit.yaml"
    roadmap.write_text("items:\n  - id: T-1.24\n  - id: T4.10a\n  - id: T4.2\n", encoding="utf-8")
    archive.write_text("items:\n  - id: T9.9\n", encoding="utf-8")
    audit.write_text("rows:\n    K09:\n      x: 1\n    K090:\n", encoding="utf-8")
    kw: dict[str, Any] = {"roadmap_paths": [roadmap, archive], "audit_path": audit}

    def go(until: Any, basis: str = "operator_deployment") -> list[str]:
        rows = {"src/a.py": {RO: basis, "why": "x", "until": until}, "src/data/": OK_REASON}
        return run(tmp_path, reasoned(rows), PATHS, **kw)

    for ok in (
        {"rec": "rec-5"},
        {"tier_item": "T-1.24"},
        {"tier_item": "T4.10a"},
        {"tier_item": "T9.9"},
        {"audit_row": "K09"},
    ):
        assert go(ok) == [], ok
    for basis in ("one_off", "repository_instance_data"):
        failed = go({"rec": "rec-5"}, basis)
        assert len(failed) == 1 and "refused" in failed[0], basis
    failed = go({"rec": "5"})
    assert len(failed) == 1 and "not rec-N" in failed[0]
    for bad in ({"tier_item": "T4.9"}, {"tier_item": "T4"}, {"tier_item": "T4.10"}, {"audit_row": "K99"}, {"audit_row": "K0"}):
        failed = go(bad)
        assert len(failed) == 1 and "names no such id" in failed[0], bad
    kw["roadmap_paths"] = [tmp_path / "missing.yaml"]
    failed = go({"tier_item": "T4.2"})
    assert len(failed) == 1 and "unreadable" in failed[0]


def test_reasons_must_be_sorted(tmp_path: Path) -> None:
    dirs = {"src/": CE, "src/data/": OK_REASON}
    files = mk(dirs, {"src/b.py": OK_REASON, "src/a.py": OK_REASON})
    failed = run(tmp_path, files, [*PATHS, "src/b.py"])
    assert len(failed) == 1 and "sorted" in failed[0] and "files" in failed[0]
    directories = mk({"src/": CE, "src/data/": OK_REASON, "src/bin/": OK_REASON}, {"src/a.py": OK_REASON})
    failed = run(tmp_path, directories, [*PATHS, "src/bin/x.py"])
    assert len(failed) == 1 and "sorted" in failed[0] and "directories" in failed[0]


CFG = ["config/a.yaml", "config/d/x.yaml", "config/d/y/z.yaml"]


def dest(paths: dict[str, Any], homes: Any = None) -> str:
    return mk({"config/": RO}, {}, destinations={"homes": HOMES if homes is None else homes, "paths": paths})


def pc(tmp_path: Path, *currents: Any) -> Path:
    rows = {f"s{i}": {"current_home": c} for i, c in enumerate(currents)}
    target = tmp_path / "pc2.yaml"
    target.write_text(yaml.safe_dump({"current_homes": rows}), encoding="utf-8")
    return target


GOOD = {"instance": ["config/a.yaml", "config/d/"], "settings": ["config/d/y/"]}


def test_destinations_good_ledger_passes(tmp_path: Path) -> None:
    assert run(tmp_path, dest(GOOD), CFG) == []


def test_destinations_unlisted_file_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, dest({"instance": ["config/a.yaml"]}), CFG)
    assert len(failed) == 1 and "config/d/x.yaml" in failed[0] and "destinations.paths" in failed[0]


def test_destinations_stale_entry_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, dest({**GOOD, "settings": ["config/d/y/", "config/gone.yaml"]}), CFG)
    assert len(failed) == 1 and "config/gone.yaml" in failed[0] and "no tracked file" in failed[0]


def test_destinations_two_homes_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, dest({"instance": ["config/a.yaml", "config/d/"], "settings": ["config/a.yaml"]}), CFG)
    assert any("both" in f and "config/a.yaml" in f for f in failed)


def test_destinations_unknown_home_fails(tmp_path: Path) -> None:
    failed = run(tmp_path, dest({**GOOD, "ghost": ["config/q"]}), CFG)
    assert any("'ghost'" in f for f in failed)


def test_destinations_deepest_directory_wins(tmp_path: Path) -> None:
    assert run(tmp_path, dest(GOOD), CFG) == []
    cfg = pc(tmp_path, "config/d/y/z.yaml")
    assert run(tmp_path, dest(GOOD), CFG, current_homes_path=cfg) == []


def test_destinations_settings_home_fails(tmp_path: Path) -> None:
    cfg = pc(tmp_path, "config/a.yaml")
    failed = run(tmp_path, dest(GOOD), CFG, current_homes_path=cfg)
    assert len(failed) == 1 and "holds no settings" in failed[0]


def test_destinations_reads_home_names(tmp_path: Path) -> None:
    homes = {"mine": {"to": "m", "holds_settings": True}}
    cfg = pc(tmp_path, "config/a.yaml")
    assert run(tmp_path, dest({"mine": ["config/a.yaml", "config/d/"]}, homes), CFG, current_homes_path=cfg) == []


def test_destinations_malformed_entries_fail(tmp_path: Path) -> None:
    bad_paths = (
        {"instance": ["config/b", "config/a.yaml"]},
        {"instance": ["config/a.yaml", "config/a.yaml"]},
        {"instance": ["docs/a.yaml"]},
        {"instance": ["config/"]},
        {"instance": ["config/d/", "config/d/x.yaml"]},
        {"instance": "config/a.yaml"},
    )
    for paths in bad_paths:
        assert len(run(tmp_path, dest(paths), CFG)) == 1, paths
    for homes in (
        {"settings": {"to": "s", "holds_settings": 1}},
        {"settings": {"to": "s", "holds_settings": "true"}},
        {},
        "x",
    ):
        assert len(run(tmp_path, dest({}, homes), CFG)) == 1, homes
    for odd in (["a"], {"homes": HOMES}):
        assert len(run(tmp_path, mk({"config/": RO}, {}, destinations=odd), CFG)) == 1, odd
    untracked = pc(tmp_path, "config/nowhere.yaml")
    assert len(run(tmp_path, dest(GOOD), CFG, current_homes_path=untracked)) == 1
    nonstring = pc(tmp_path, 7)
    assert len(run(tmp_path, dest(GOOD), CFG, current_homes_path=nonstring)) == 1
    assert len(run(tmp_path, dest(GOOD), CFG, current_homes_path=tmp_path / "missing.yaml")) == 1
    broken = tmp_path / "broken.yaml"
    broken.write_text(": : [", encoding="utf-8")
    assert len(run(tmp_path, dest(GOOD), CFG, current_homes_path=broken)) == 1


def test_destinations_live_table() -> None:
    failed: list[str] = []
    mod.validate_release_classification(failed)
    assert [f for f in failed if "destinations" in f] == []


SH = {**HOMES, "stays": {"to": "x", "holds_settings": False}}
FILES = ["config/a.yaml", "config/b.yaml", "config/c.yaml"]


def led(paths: dict[str, Any], homes: Any = None) -> str:
    return dest(paths, SH if homes is None else homes)


def rise(tmp_path: Path, head: dict[str, Any], base: dict[str, Any], files: list[str] = FILES, **kw: Any) -> list[str]:
    return run(tmp_path, led(head), files, base_text=led(base), **kw)


def test_destinations_count_rise_against_base_fails(tmp_path: Path) -> None:
    base = {"instance": ["config/a.yaml"], "stays": ["config/b.yaml", "config/c.yaml"]}
    new = {"instance": ["config/a.yaml", "config/d.yaml"], "stays": ["config/b.yaml", "config/c.yaml"]}
    failed = rise(tmp_path, new, base, [*FILES, "config/d.yaml"])
    assert len(failed) == 1 and "rose from 1 at the base to 2" in failed[0] and "stays" in failed[0]
    two_parts = {"instance": ["config/a.yaml", "config/b.yaml", "config/c.yaml"]}
    assert len(rise(tmp_path, two_parts, {"instance": ["config/a.yaml"], "stays": ["config/b.yaml"]}, FILES)) == 1


def test_destinations_count_neutral_changes_pass(tmp_path: Path) -> None:
    base = {"instance": ["config/a.yaml"], "stays": ["config/b.yaml"]}
    assert rise(tmp_path, {"instance": ["config/b.yaml"], "stays": ["config/a.yaml"]}, base, FILES[:2]) == []
    assert rise(tmp_path, {"instance": ["config/a.yaml"], "stays": ["config/b.yaml", "config/c.yaml"]}, base) == []
    assert rise(tmp_path, {"instance": ["config/a.yaml", "config/b.yaml"]}, base, FILES[:2]) == []


def test_destinations_count_ignores_file_under_directory_entry(tmp_path: Path) -> None:
    base = {"instance": ["config/d/"], "stays": ["config/b.yaml"]}
    assert rise(tmp_path, base, base, ["config/d/x.yaml", "config/d/y.yaml", "config/b.yaml"]) == []


def test_destinations_count_skips_without_base(tmp_path: Path) -> None:
    head = {"instance": ["config/a.yaml", "config/b.yaml"], "stays": ["config/c.yaml"]}
    small = {"instance": ["config/a.yaml"], "stays": ["config/b.yaml", "config/c.yaml"]}
    assert run(tmp_path, led(head), FILES) == []
    for odd in ({"homes": SH}, {"homes": SH, "paths": []}, {"homes": SH, "paths": {"instance": "config/a.yaml"}}):
        assert run(tmp_path, led(head), FILES, base_text=mk({"config/": RO}, {}, destinations=odd)) == []
    bad = {"instance": [["config/a.yaml"]], "stays": ["config/c.yaml"]}
    assert len(run(tmp_path, led(bad), FILES, base_text=led(small))) == 1
    nodest = mk({"config/": RO}, {})
    assert run(tmp_path, led(head), FILES, base_text=nodest.replace("destinations", "other")) == []
    no_stays_homes = {"instance": HOMES["instance"], "settings": HOMES["settings"]}
    failed = run(tmp_path, led(small, no_stays_homes), FILES, base_text=led(small))
    assert any("no 'stays' home" in f for f in failed)


FALLING = ["src/app/a.py", "src/app/b.py", "src/run.py", "src/z.py"]


def shipping(rows: list[Any] | None = None) -> str:
    dirs, both = {"src/": RO, "src/app/": CE}, {"src/run.py": {"candidate": CE, "rec": "rec-1"}, "src/z.py": split([CE, RO])}
    return mk(dirs, both, pins={"split_max": 1, "candidate_max": 1}, amendment_log=rows or [])


def test_demoted_shipping_row_needs_a_reason(tmp_path: Path) -> None:
    def fallen(log: Any, base_log: list[Any] | None = None) -> list[str]:
        return run(tmp_path, mk({"src/": RO}, {}, amendment_log=log), FALLING, base_text=shipping(base_log))

    failed = fallen([])
    one = "(1 path(s), such as src/{0})".format
    assert len(failed) == 1 and mod.DEMOTED_FIX in failed[0]
    assert f"src/app/ (2 path(s), such as src/app/a.py), src/run.py {one('run.py')}, src/z.py {one('z.py')}" in failed[0]
    said = amended("rec-7: src/app/, src/run.py and src/z.py stay out.")
    assert fallen(said) == []
    assert fallen([*amended("PLAN-x: src/app/ stays out."), *amended("Decision 9: src/z.py, src/run.py.")]) == []
    for log in (
        "x",
        ["x"],
        amended(3),
        amended("src/app/, src/run.py and src/z.py stay out."),
        amended("rec-7: src/app/a.py, src/run.pyi, docs/src/z.py"),
    ):
        assert len(fallen(log)) == 1, log
    assert len(fallen(said, said)) == 1, "a row the base already holds settles nothing new"


def test_a_path_that_keeps_a_row_is_not_demoted(tmp_path: Path) -> None:
    moved = mk({"src/": RO}, {"src/app/a.py": CE, "src/app/b.py": CE, "src/run.py": CE, "src/z.py": RSD})
    assert run(tmp_path, moved, FALLING, base_text=shipping()) == []
    base = mk({"src/": CE}, {})
    bare = run(tmp_path, reasoned({}), PATHS, base_text=base)
    assert len(bare) == 1 and "no reason for" in bare[0], "an override row answers to the reasons leg alone"
    assert run(tmp_path, reasoned(BOTH), PATHS, base_text=base) == []
    assert run(tmp_path, reasoned(BOTH), PATHS, base_text=mk({}, {})) == []


@pytest.mark.parametrize("base_apart", [False, True])
def test_a_row_change_needs_a_new_log_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_apart: bool) -> None:
    base = mk({"src/": CE, "tools/": RO}, {}, amendment_log=amended("rec-1: seeded."))
    head = mk({"src/": "optional_profile", "tools/": RO}, {}, amendment_log=amended("rec-1: seeded."))
    failed = judge_with_git(tmp_path, monkeypatch, base, head, base_apart=base_apart)
    assert len(failed) == 1 and "logged: directories changed" in failed[0]


def test_a_changed_reason_alone_needs_a_new_log_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base, head = (
        mk({"src/": CE, "tools/": RO}, {"src/a.py": {RO: "one_off", "why": why}}, amendment_log=amended("rec-1: seeded."))
        for why in ("old", "new")
    )
    failed = judge_with_git(tmp_path, monkeypatch, base, head, base_apart=True)
    assert len(failed) == 1 and "logged: files changed" in failed[0]


def test_a_shipping_command_that_names_our_contract_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = tmp_path / ".claude" / "commands" / "demo.md"
    command.parent.mkdir(parents=True)
    command.write_text("See docs/contracts/git-ops.yaml.\n", encoding="utf-8")
    monkeypatch.setattr(mod.shipped_prose, "_project_root", lambda paths: tmp_path)
    text = mk({"docs/": RO}, {".claude/commands/demo.md": RSD})
    failed = run(tmp_path, text, [".claude/commands/demo.md", "docs/a.md"])
    assert len(failed) == 1 and "ships: .claude/commands/demo.md:1 " in failed[0] and "git-ops.yaml" in failed[0]
