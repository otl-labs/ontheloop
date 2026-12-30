"""Tests for validate_schedule_register (rec-5970, Decision 297)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.misc.validate_schedule_register import render_aws_cron, validate_schedule_register
from tests.fixtures import port_registry

_REPO = Path(__file__).resolve().parents[3]
_REGISTER = "config/lambda/scheduled_workflow_dispatcher/schedules.yaml"
_PROJECT = "ontheloop/project.yaml"
_CONTRACTS = ("project-configuration", "ports", "path-roles")
_WORKFLOW = "on:\n  schedule:\n    - cron: '17 * * * *'\n  workflow_dispatch: {}\njobs: {}\n"


def _row(**over: object) -> dict[str, object]:
    row: dict[str, object] = {"workflow": "w.yml", "cron": "17 * * * *", "aws_cron": "cron(17 * * * ? *)"}
    row.update(over)
    return row


def _tree(
    tmp_path: Path,
    rows: dict[str, object] | None = None,
    workflow: str | None = _WORKFLOW,
    project: str = "schema_version: 1\nports: {scheduling: {adapter: eventbridge}}\n",
) -> Path:
    (tmp_path / "docs/contracts").mkdir(parents=True)
    for name in _CONTRACTS:
        shutil.copy(_REPO / f"docs/contracts/{name}.yaml", tmp_path / f"docs/contracts/{name}.yaml")
    (tmp_path / port_registry.STATUS_REL).parent.mkdir(parents=True)
    shutil.copy(_REPO / port_registry.STATUS_REL, tmp_path / port_registry.STATUS_REL)
    (tmp_path / _PROJECT).write_text(project, encoding="utf-8")
    register = tmp_path / _REGISTER
    register.parent.mkdir(parents=True)
    register.write_text(yaml.safe_dump({"schedules": {"w": _row()} if rows is None else rows}), encoding="utf-8")
    if workflow is not None:
        (tmp_path / ".github/workflows").mkdir(parents=True)
        (tmp_path / ".github/workflows/w.yml").write_text(workflow, encoding="utf-8")
    return tmp_path


def _run(root: Path | None = None) -> list[str]:
    failed: list[str] = []
    validate_schedule_register(failed, root=root)
    return failed


def _output(root: Path, capsys: pytest.CaptureFixture[str]) -> str:
    _run(root)
    return capsys.readouterr().out


def test_every_on_schedule_matches_its_register_row(tmp_path: Path) -> None:
    assert _run() == []
    root = _tree(tmp_path, {"w": _row(cron="18 * * * *", aws_cron="cron(18 * * * ? *)")})
    assert _run(root) == ["Schedule register"]


def test_green_tmp_tree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(_tree(tmp_path)) == []
    assert "PASS" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("workflow", "text"),
    [
        (None, "unreadable"),
        ("on:\n  schedule:\n    - cron: '17 * * * *'\njobs: {}\n", "workflow_dispatch"),
        (
            "on:\n  schedule:\n    - cron: '17 * * * *'\n    - cron: '18 * * * *'\n  workflow_dispatch: {}\n",
            "2 on.schedule entries",
        ),
        ("on:\n  workflow_dispatch: {}\n", "0 on.schedule entries"),
        ("on: [\n", "unreadable"),
        ("- a\n- b\n", "does not declare workflow_dispatch"),
    ],
)
def test_workflow_problems_are_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], workflow: str | None, text: str
) -> None:
    assert text in _output(_tree(tmp_path, workflow=workflow), capsys)


def test_null_workflow_dispatch_counts_as_declared(tmp_path: Path) -> None:
    workflow = "on:\n  schedule:\n    - cron: '17 * * * *'\n  workflow_dispatch:\njobs: {}\n"
    assert _run(_tree(tmp_path, workflow=workflow)) == []


def test_yaml_true_on_key_is_read(tmp_path: Path) -> None:
    workflow = "True:\n  schedule:\n    - cron: '17 * * * *'\n  workflow_dispatch: {}\n"
    assert _run(_tree(tmp_path, workflow=workflow)) == []


@pytest.mark.parametrize(
    ("rows", "text"),
    [
        ({"w": _row(workflow="../x.yml")}, "not a file name"),
        ({"w": _row(workflow="a/b.yml")}, "not a file name"),
        ({"w": "text"}, "not a mapping"),
        ({"w": {"workflow": "w.yml", "aws_cron": "cron(17 * * * ? *)"}}, "no cron"),
        ({"w": _row(aws_cron="cron(0 * * * ? *)")}, "differs from the rendering"),
        ({"w": _row(cron="*/0 * * * *")}, "step of zero"),
    ],
)
def test_row_problems_are_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rows: dict[str, object], text: str
) -> None:
    assert text in _output(_tree(tmp_path, rows=rows), capsys)


def test_register_not_a_mapping_is_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)
    (root / _REGISTER).write_text("schedules: [a]\n", encoding="utf-8")
    assert "schedules is not a mapping" in _output(root, capsys)
    (root / _REGISTER).write_text("a: [\n", encoding="utf-8")
    assert "unreadable" in _output(root, capsys)


@pytest.mark.parametrize(
    ("cron", "aws"),
    [
        ("17 * * * *", "cron(17 * * * ? *)"),
        ("0 */3 * * *", "cron(0 0/3 * * ? *)"),
        ("43 */24 * * *", "cron(43 0 * * ? *)"),
        ("*/90 * * * *", "cron(0 * * * ? *)"),
        ("0 10 * * 1", "cron(0 10 ? * MON *)"),
        ("0 10 * * 0", "cron(0 10 ? * SUN *)"),
        ("0 10 * * 7", "cron(0 10 ? * SUN *)"),
        ("0 6 4 * *", "cron(0 6 4 * ? *)"),
        ("0 6 1-5 3 *", "cron(0 6 1-5 3 ? *)"),
    ],
)
def test_aws_cron_renders_from_cron(cron: str, aws: str) -> None:
    assert render_aws_cron(cron) == aws


@pytest.mark.parametrize(
    "cron",
    [
        "0 6 */2 * *",
        "0 6 1 */3 *",
        "0 6 L * *",
        "*/0 * * * *",
        "* * * *",
        "0 6 4 * 1",
        "0 6 * * 1-5",
        "0 6 * * 9",
        "0,5 * * * *",
    ],
)
def test_unsupported_cron_is_a_value_error(cron: str) -> None:
    with pytest.raises(ValueError):
        render_aws_cron(cron)


@pytest.mark.parametrize(
    "project",
    [
        "schema_version: 1\nports: {scheduling: {adapter: local_cron}}\n",
        "schema_version: 1\nports: {scheduling: {adapter: nope}}\n",
        "a: [\n",
    ],
)
def test_unresolvable_adapter_is_a_finding_not_a_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], project: str
) -> None:
    out = _output(_tree(tmp_path, project=project), capsys)
    assert "ports.scheduling.adapter" in out


def test_adapter_without_ports_entry_is_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)
    (root / "docs/contracts/ports.yaml").write_text("ports: []\n", encoding="utf-8")
    assert _run(root) == ["Schedule register"]
    assert "FAIL" in capsys.readouterr().out


def test_a_registry_without_the_scheduling_port_is_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)
    port_registry.change(root, lambda d: d.update(ports=[p for p in d["ports"] if p["id"] != "scheduling"]))
    assert "docs/contracts/ports.yaml: no scheduling port" in _output(root, capsys)


def test_tight_floor_needs_eventbridge(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tight = {"w": _row(liveness_floor="tight")}
    github = "schema_version: 1\n"
    assert _run(_tree(tmp_path / "a", rows=tight)) == []
    assert _run(_tree(tmp_path / "b", rows=tight, project=github)) == ["Schedule register"]
    assert "needs ports.scheduling.adapter eventbridge" in capsys.readouterr().out
    assert _run(_tree(tmp_path / "c", project=github)) == []
    assert _run(_tree(tmp_path / "d", rows={"w": _row(liveness_floor="loose")})) == ["Schedule register"]
    assert "is not tight" in capsys.readouterr().out


def test_scheduling_adapter_resolves_to_its_own_row(tmp_path: Path) -> None:
    from scripts.settings import load

    assert load().get("ports.scheduling.adapter").value == "eventbridge"
    root = _tree(tmp_path, project="schema_version: 1\n")
    assert load(root).get("ports.scheduling.adapter").value == "github_cron"


def test_live_register_rows_have_cron() -> None:
    rows = yaml.safe_load((_REPO / _REGISTER).read_text(encoding="utf-8"))["schedules"]
    assert all("cron" in row for row in rows.values())


@pytest.mark.parametrize("on_key", ["on: workflow_dispatch\n", "on: [workflow_dispatch, push]\n"])
def test_scalar_and_list_on_forms_are_read(tmp_path: Path, capsys: pytest.CaptureFixture[str], on_key: str) -> None:
    assert "0 on.schedule entries" in _output(_tree(tmp_path, workflow=on_key), capsys)


def test_missing_ports_contract_is_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)
    (root / "docs/contracts/ports.yaml").unlink()
    assert _run(root) == ["Schedule register"]
    assert "FAIL" in capsys.readouterr().out


def test_a_missing_build_status_file_is_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)
    (root / port_registry.STATUS_REL).unlink()
    assert port_registry.STATUS_REL in _output(root, capsys)


def test_adapter_not_marked_implemented_is_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path)

    def pending(registry: dict[str, Any]) -> None:
        for port in registry["ports"]:
            if port["id"] == "scheduling":
                for adapter in port["adapters"]:
                    adapter["status"] = "pending"

    port_registry.change(root, pending)
    assert "is not an implemented adapter" in _output(root, capsys)
