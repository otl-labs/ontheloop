"""Each ports.yaml adapter names the cloud it needs (rec-6726, Decision 224 clause 4)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import _manifest
from scripts.checks.contracts.validate_ports_contract import PortsBody, _check_clouds, _rule_findings

_REPO = Path(__file__).resolve().parents[3]
_PORTS = "docs/contracts/ports.yaml"
_INPUTS = ("docs/contracts/import-boundary.yaml", "docs/contracts/project-configuration.yaml")


def _data() -> dict[str, Any]:
    return yaml.safe_load((_REPO / _PORTS).read_text(encoding="utf-8"))


def _adapter(data: dict[str, Any], ref: str) -> dict[str, Any]:
    port_id, adapter_id = ref.split(".")
    port = next(p for p in data["ports"] if p["id"] == port_id)
    return next(a for a in port["adapters"] if a["id"] == adapter_id)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for rel in _INPUTS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_REPO / rel, tmp_path / rel)
    return tmp_path


def _findings(root: Path, data: dict[str, Any]) -> list[str]:
    return _check_clouds(PortsBody.model_validate(data), root)


def test_real_adapters_satisfy_the_cloud_rules(root: Path) -> None:
    assert _findings(root, _data()) == []


def test_rejects_adapter_with_unknown_cloud(root: Path) -> None:
    data = _data()
    _adapter(data, "scheduling.eventbridge")["cloud"] = "no_such_cloud"
    (finding,) = _findings(root, data)
    assert "scheduling.eventbridge" in finding and "'no_such_cloud'" in finding


def test_the_ports_rules_run_the_cloud_rule() -> None:
    data = _data()
    _adapter(data, "scheduling.eventbridge")["cloud"] = "no_such_cloud"
    (finding,) = _rule_findings(PortsBody.model_validate(data), _REPO)
    assert "scheduling.eventbridge" in finding and "'no_such_cloud'" in finding


def test_rejects_adapter_that_states_no_cloud() -> None:
    data = _data()
    del _adapter(data, "scheduling.local_cron")["cloud"]
    with pytest.raises(ValueError, match=r"adapters\.\d+\.cloud\s+Field required"):
        PortsBody.model_validate(data)


def test_rejects_null_cloud_on_an_adapter_that_imports_the_vendor_sdk(root: Path) -> None:
    data = _data()
    _adapter(data, "content_blobs.s3")["cloud"] = None
    (finding,) = _findings(root, data)
    assert "content_blobs.s3" in finding and "family_adapters" in finding


@pytest.mark.parametrize(
    ("rel", "key", "value", "message"),
    [
        (_INPUTS[1], "clouds", "aws", "project-configuration.yaml: clouds is not a list"),
        (_INPUTS[0], "family_adapters", ["aws"], "import-boundary.yaml: family_adapters is not a mapping"),
    ],
)
def test_rejects_a_cloud_input_of_the_wrong_shape(root: Path, rel: str, key: str, value: object, message: str) -> None:
    body = yaml.safe_load((root / rel).read_text(encoding="utf-8"))
    body[key] = value
    (root / rel).write_text(yaml.safe_dump(body), encoding="utf-8")
    assert _findings(root, _data()) == [message]


@pytest.mark.parametrize(
    "ref",
    ["scheduling.eventbridge", "persona_compute_host.fargate", "orchestration_host.step_functions"],
)
def test_aws_adapter_without_an_sdk_family_row_names_aws(ref: str) -> None:
    assert _adapter(_data(), ref)["cloud"] == "aws"


@pytest.mark.parametrize("path", _INPUTS)
def test_an_edit_to_either_cloud_input_selects_the_ports_check(path: str) -> None:
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_ports_contract")
    assert path in (entry.pre_globs or ())
