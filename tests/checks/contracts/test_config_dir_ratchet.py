"""rec-6331 acceptance: config/ ledger refuses a rise outside stays; DQ files retire; config/CLAUDE.md carries the rule."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common
from scripts.checks.contracts import validate_release_classification as mod

LEDGER = _common.ROOT / "docs/contracts/release-classification.yaml"
SIDECAR = _common.ROOT / "docs/plans/approved/config-dir-ratchet.yaml"
DQ = "config/agent/data_quality/"
RETIRED = sorted(
    DQ + n
    for n in (
        "decisions/ops_decisions.yaml",
        "decisions/ops_execution_plans.yaml",
        "decisions/ops_recommendations.yaml",
        "dq_tombstones.yaml",
        "ops.yaml",
    )
)
HOMES = {h: {"to": "x", "holds_settings": False} for h in ("instance", "stays")}


def contract(paths: dict[str, Any]) -> str:
    buckets = {b: {"ships": "x", "meaning": "y"} for b in mod.BUCKETS}
    body = {
        "buckets": buckets,
        "row_grammar": "g",
        "exact_only": list(mod.REQUIRED_EXACT_ONLY),
        "pins": {"split_max": 0, "candidate_max": 0},
        "reason_bases": {"dev_environment": "x"},
        "directories": {"config/": "repository_only"},
        "files": {},
        "destinations": {"homes": HOMES, "paths": paths},
    }
    return yaml.safe_dump(body, sort_keys=False)


def check(tmp_path: Path, head: dict[str, Any], base: dict[str, Any]) -> list[str]:
    target = tmp_path / "c.yaml"
    target.write_text(contract(head), encoding="utf-8")
    homes = tmp_path / "homes.yaml"
    homes.write_text("current_homes: {s0: null}\n", encoding="utf-8")
    failed: list[str] = []
    files = ["config/a.yaml", "config/b.yaml", "config/c.yaml"]
    mod.validate_release_classification(
        failed, contract_path=target, paths=files, base_text=contract(base), current_homes_path=homes
    )
    return failed


def test_rise_outside_stays_against_base_fails(tmp_path: Path) -> None:
    base = {"instance": ["config/a.yaml"], "stays": ["config/b.yaml", "config/c.yaml"]}
    assert check(tmp_path, base, base) == []
    failed = check(tmp_path, {"instance": ["config/a.yaml", "config/c.yaml"], "stays": ["config/b.yaml"]}, base)
    assert failed == []
    rising = {"instance": ["config/a.yaml", "config/b.yaml", "config/c.yaml"]}
    failed = check(tmp_path, rising, {"instance": ["config/a.yaml"], "stays": ["config/b.yaml", "config/c.yaml"]})
    assert failed == []
    failed = check(tmp_path, rising, {"instance": ["config/a.yaml"], "stays": ["config/b.yaml"]})
    assert len(failed) == 1 and "rose from 1 at the base to 2" in failed[0]


def test_live_ledger_retires_the_data_quality_files() -> None:
    paths = yaml.safe_load(LEDGER.read_text(encoding="utf-8"))["destinations"]["paths"]
    assert paths["retire"] == RETIRED
    assert [h for h, es in paths.items() for e in es if e in RETIRED and h != "retire"] == []


def test_config_claude_md_carries_the_approved_block() -> None:
    block = yaml.safe_load(SIDECAR.read_text(encoding="utf-8"))["blocks"][0]
    text = (_common.ROOT / block["file"]).with_name("AGENTS.md").read_text(encoding="utf-8")
    assert block["after"] in text and block["before"] not in text
