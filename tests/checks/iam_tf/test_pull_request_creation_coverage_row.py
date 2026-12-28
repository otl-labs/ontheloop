"""The pull request creation policy, set by hand, is recorded with its page and the read that proves it (rec-7542)."""

from __future__ import annotations

import importlib
from pathlib import Path

import yaml

coverage = importlib.import_module("scripts.checks.iam_tf.validate_github_settings_coverage")
ROOT = Path(__file__).resolve().parents[3]
ROW_ID = "pull_request_creation_policy"


def test_row_records_the_live_policy_and_its_read() -> None:
    doc = yaml.safe_load((ROOT / coverage.LIST_PATH).read_text(encoding="utf-8"))
    rows = [r for r in doc["rows"] if r["id"] == ROW_ID]
    assert len(rows) == 1, f"{coverage.LIST_PATH} has {len(rows)} rows with id {ROW_ID}"
    row = rows[0]
    assert (row["state"], row["reason_class"], row["scope"]) == ("by_hand", "provider_gap", "repository")
    assert "Keep Collaborators only" in row["reason"]
    assert row["ui_path"] == "Repo Settings -> General -> Features -> Pull requests"
    assert "--jq .pull_request_creation_policy returns collaborators_only" in row["verify"]
