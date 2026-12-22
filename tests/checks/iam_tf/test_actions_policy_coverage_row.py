"""The hand-set Actions policy admitting pull_request_target is recorded and names every workflow it must cover (rec-6052)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any

import yaml

coverage = importlib.import_module("scripts.checks.iam_tf.validate_github_settings_coverage")
fence = importlib.import_module("scripts.checks.ci_guards.validate_trusted_plan_environment")

ROOT = Path(__file__).resolve().parents[3]
ROW_ID = "actions_policy.pull_request_target_exceptions"
EVENT = "pull_request_target"
TARGET_RE = re.compile(r"\.github/workflows/([\w.-]+\.ya?ml)")


def _row() -> dict[str, str]:
    doc = yaml.safe_load((ROOT / coverage.LIST_PATH).read_text(encoding="utf-8"))
    rows = [r for r in doc["rows"] if r["id"] == ROW_ID]
    assert len(rows) == 1, f"{coverage.LIST_PATH} has {len(rows)} rows with id {ROW_ID}"
    return rows[0]


def _event_workflows() -> set[str]:
    paths = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    loaded: dict[str, dict[str, Any]] = {p.name: fence._load(str(p)) for p in paths}
    return {name for name, wf in loaded.items() if EVENT in fence._triggers(wf)}


def test_policy_row_records_the_hand_set_policy() -> None:
    row = _row()
    assert (row["state"], row["scope"], row["ref"]) == ("by_hand", "repository", "gates.agent_user.id")
    assert "allowed actors benjamin-blake and the ref'd agent account" in row["reason"]
    assert f"allowed event {EVENT}" in row["reason"]
    assert row["ui_path"] == "Repo Settings -> Actions -> Policies -> pull_request_target_exceptions"
    assert "startup_failure" in row["verify"]


def test_every_pull_request_target_workflow_is_a_policy_target() -> None:
    needed, row = _event_workflows(), _row()
    assert fence.TRUSTED_WORKFLOWS <= needed
    assert set(TARGET_RE.findall(row["reason"])) == needed, (
        f"change the policy's targets first ({row['ui_path']}), then the row"
    )
