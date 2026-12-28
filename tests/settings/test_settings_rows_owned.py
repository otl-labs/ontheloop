"""rec-6302: no registry row is owned by the rehomed T4.24 c16; the job cap and transport rows read through the loader."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

from scripts.paths import release_root
from scripts.settings import load
from scripts.settings.current_homes import load_current_homes
from scripts.settings.schema import load_schema
from src.common import ops_verbs_transport

REPO = Path(__file__).resolve().parents[2]
CAP = "ports.verdict_plane.github_actions.concurrent_job_cap"
TRANSPORT = "ports.ops_verbs.function_url.transport"


def _rows() -> list[dict]:
    doc = yaml.safe_load((REPO / "docs/contracts/project-configuration.yaml").read_text(encoding="utf-8"))
    return doc["settings"]


def test_no_open_row_owned_by_t4_24_c16() -> None:
    owners = {i: (entry or {}).get("owning_item") for i, entry in load_current_homes().items()}
    assert set(owners) == {r["id"] for r in _rows()} and [k for k, v in owners.items() if v == "T4.24:c16"] == []


def test_job_cap_and_transport_rows_resolved(tmp_path: Path) -> None:
    homes = load_current_homes()
    assert homes[CAP]["current_home"] == "ontheloop/project.yaml"
    assert homes[CAP]["status"] == "resolved"
    assert homes[TRANSPORT]["current_home"] == "ontheloop/.local/config.yaml"
    assert homes[TRANSPORT]["status"] == "resolved"
    project = yaml.safe_load((REPO / "ontheloop/project.yaml").read_text(encoding="utf-8"))
    held = project["ports"]["verdict_plane"]["github_actions"]["concurrent_job_cap"]
    cap = load(REPO, env={}).get(CAP)
    assert (cap.value, cap.layer) == (held, "project_file")
    capacity = yaml.safe_load((REPO / "docs/contracts/actions-capacity.yaml").read_text(encoding="utf-8"))
    assert "concurrent_jobs" not in capacity["cap"]
    assert cap.value > capacity["trigger"]["slot_demand"]["threshold"]
    (tmp_path / "ontheloop").mkdir()
    (tmp_path / "ontheloop" / "project.yaml").write_text("schema_version: 1\n", encoding="utf-8")
    got = load(tmp_path, env={}).get(TRANSPORT)
    assert (got.value, got.layer) == ("function_url", "built_in_default")


def test_lambda_transport_constant_equals_the_cloud_default() -> None:
    row = load_schema(release_root()).row_for_key(TRANSPORT)
    assert row is not None
    saved = sys.modules.get("scripts.settings")
    sys.modules["scripts.settings"] = None  # type: ignore[assignment]
    try:
        absent_loader_is_execute_api = ops_verbs_transport.api_transport({ops_verbs_transport.TRANSPORT_ENV: "execute_api"})
    finally:
        if saved is None:
            sys.modules.pop("scripts.settings", None)
        else:
            sys.modules["scripts.settings"] = saved
    answer = "execute_api" if absent_loader_is_execute_api else "function_url"
    assert answer == row.default_cloud == "function_url"
