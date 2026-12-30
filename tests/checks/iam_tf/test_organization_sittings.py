"""The operator's sitting scripts for terraform/organization stop in any account but the right one (rec-7724)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from scripts.organization_sittings import filter_check, plan_summary
from tests.checks.iam_tf._organization_sittings import ENTRY_SCRIPTS, MANAGEMENT, OTHER, SITTINGS, World, run_sitting

_WRONG = {
    "wrong number typed": (World(typed=OTHER), "WRONG_ACCOUNT"),
    "nothing typed": (World(typed=""), "WRONG_ACCOUNT"),
    "no organization": (World(master=""), "ORGANIZATION_ABSENT"),
    "a member account": (World(master=OTHER), "NOT_MANAGEMENT_ACCOUNT"),
    "workload role present": (World(probe="present"), "WORKLOAD_ACCOUNT"),
    "workload probe denied": (World(probe="AccessDenied"), "WORKLOAD_CHECK_UNREADABLE"),
}


@pytest.mark.parametrize("script", sorted(ENTRY_SCRIPTS))
@pytest.mark.parametrize("case", sorted(_WRONG))
def test_wrong_account_stops_before_any_write(script: str, case: str, tmp_path: Path) -> None:
    world, line = _WRONG[case]
    result = run_sitting(script, world, tmp_path)
    assert result.code != 0
    assert line in result.out
    assert "ACCOUNT_OK" not in result.out
    assert result.writes == []


@pytest.mark.parametrize("script", sorted(ENTRY_SCRIPTS))
def test_wrong_identity_stops_before_the_prompt(script: str, tmp_path: Path) -> None:
    result = run_sitting(script, World(arn=f"arn:aws:iam::{MANAGEMENT}:user/someone"), tmp_path)
    assert result.code != 0
    assert "NOT_ROOT" in result.out or "ADMIN_CHAIN_ABSENT" in result.out
    assert result.writes == []


@pytest.mark.parametrize("script", sorted(ENTRY_SCRIPTS))
def test_right_account_passes_and_prints_no_number(script: str, tmp_path: Path) -> None:
    result = run_sitting(script, World(typed="1111-1111-1111"), tmp_path)
    assert "ACCOUNT_OK" in result.out
    assert MANAGEMENT not in result.out


def test_seed_creates_the_admin_lane(tmp_path: Path) -> None:
    result = run_sitting("seed.sh", World(), tmp_path)
    assert result.code == 0 and "SEED_OK" in result.out
    assert [c.split()[1] for c in result.writes] == [
        "create-user",
        "create-group",
        "put-group-policy",
        "add-user-to-group",
        "create-role",
        "put-role-policy",
    ]


def test_every_script_is_an_entry_or_a_sourced_part() -> None:
    names = {p.name for p in SITTINGS.glob("*.sh")}
    assert names == set(ENTRY_SCRIPTS) | {"account_check.sh", "terraform_setup.sh"}
    for name in ENTRY_SCRIPTS:
        assert "\numask 077\n" in (SITTINGS / name).read_text(encoding="utf-8"), name


def test_plan_summary_prints_counts_and_no_value(tmp_path: Path) -> None:
    rows = [
        {
            "address": "aws_organizations_organization.this",
            "type": "aws_organizations_organization",
            "change": {
                "actions": ["update"],
                "importing": {"id": "o-secret"},
                "before": {"a": 1, "b": "v"},
                "after": {"a": 2, "b": "v"},
            },
        },
        {"address": "aws_x.y", "type": "aws_x", "change": {"actions": ["create"], "before": None, "after": {"n": "hidden"}}},
        {"address": "aws_x.z", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}}},
    ]
    plan = tmp_path / "p.json"
    plan.write_text(json.dumps({"resource_changes": rows}), encoding="utf-8")
    out = plan_summary.summary(json.loads(plan.read_text(encoding="utf-8")))
    assert out[:3] == [
        "COUNT 1 create aws_x",
        "COUNT 1 import update aws_organizations_organization",
        "IMPORT_CHANGE aws_organizations_organization.this a",
    ]
    assert re.fullmatch(r"PLAN_DIGEST [0-9a-f]{64}", out[3]) and len(out) == 4


@pytest.mark.parametrize(
    "plan", [{"resource_changes": [{"address": "a.b", "type": "a", "change": {"actions": ["no-op"]}}]}, {}]
)
def test_plan_summary_reads_a_plan_with_no_change(plan: dict) -> None:
    assert plan_summary.summary(plan) == [f"PLAN_DIGEST {hashlib.sha256(b'').hexdigest()}"]


def _filter_files(tmp_path: Path, must_match: list[str]) -> tuple[str, str]:
    fixture, plan = tmp_path / "events.json", tmp_path / "plan.json"
    fixture.write_text(json.dumps({"events": [{"name": "e1", "event": {}, "must_match": must_match}]}), encoding="utf-8")
    change = {"type": "aws_cloudwatch_log_metric_filter", "index": "f1", "change": {"after": {"pattern": "p"}}}
    plan.write_text(json.dumps({"resource_changes": [change]}), encoding="utf-8")
    return str(fixture), str(plan)


@pytest.mark.parametrize(("matched", "code"), [(True, 0), (False, 1)])
def test_filter_check_reports_a_mismatch(
    matched: bool, code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr(filter_check, "matches", lambda pattern, event: matched)
    assert filter_check.main(*_filter_files(tmp_path, ["f1"])) == code
    assert capsys.readouterr().out.startswith("FILTERS OK " if matched else "MISMATCH ")


def test_filter_check_refuses_a_plan_without_a_named_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(filter_check, "matches", lambda pattern, event: True)
    assert filter_check.main(*_filter_files(tmp_path, ["f1", "f2"])) == 1


def test_state_bucket_has_one_name_everywhere() -> None:
    """The script creates the bucket, the root imports it and the grant names it: one spelling, per account and region."""
    stem = "agent-platform-organization-tfstate-"
    root = SITTINGS.parent
    assert f'BUCKET="{stem}$ACCOUNT-$REGION"' in (SITTINGS / "terraform_setup.sh").read_text(encoding="utf-8")
    assert f'"{stem}${{data.aws_caller_identity.current.account_id}}-${{var.aws_region}}"' in (
        root / "state_bucket.tf"
    ).read_text(encoding="utf-8")
    grant = json.loads((root / "policies" / "organization_admin.json.tftpl").read_text(encoding="utf-8"))
    names = {a for s in grant["Statement"] for a in s["Resource"] if isinstance(s["Resource"], list) and "tfstate" in a}
    assert {a.split(":::")[1].split("/")[0] for a in names} == {f"{stem}${{account_id}}-${{region}}"}


def test_organization_is_adopted_by_its_live_id() -> None:
    """The operator's console-made Organization is imported; the id has no default, so none is ever committed."""
    organization = (SITTINGS.parent / "organization.tf").read_text(encoding="utf-8")
    assert re.search(r"import \{\s*to = aws_organizations_organization\.this\s*id = var\.organization_id\s*\}", organization)
    variable = (SITTINGS.parent / "variables.tf").read_text(encoding="utf-8").split('variable "organization_id" {')[1]
    assert "default" not in variable.split("\n}\n")[0]
