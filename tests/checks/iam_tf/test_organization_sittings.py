"""The operator's sitting scripts for terraform/organization stop in any account but the right one (rec-7724)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from scripts.organization_sittings import filter_check, plan_summary
from tests.checks.iam_tf._organization_sittings import (
    ENTRY_SCRIPTS,
    FIRST_SCRIPTS,
    MANAGEMENT,
    MEMBER_SCRIPTS,
    OTHER,
    SIT,
    SITTINGS,
    World,
    run_sitting,
)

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
    names = {p.name for p in SITTINGS.glob("*.sh")} - {*MEMBER_SCRIPTS, *FIRST_SCRIPTS}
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


@pytest.mark.parametrize("script", ["preplan.sh", "apply.sh"])
@pytest.mark.parametrize(
    ("answer", "code", "line"),
    [
        ("(AccessDenied)", "254", "ACCOUNTS_UNREADABLE"),
        (f"{SIT}\\t{OTHER}", "0", "SIT_NOT_UNIQUE"),
        (SIT, "0", "SIT_MEMBERS 1"),
    ],
)
def test_a_doubtful_member_list_stops_the_plan(script: str, answer: str, code: str, line: str, tmp_path: Path) -> None:
    result = run_sitting(script, World(replies=(("*Name=='SIT'*", answer, code),)), tmp_path)
    assert result.code != 0 and line in result.out and SIT not in result.out and result.writes == []
    assert ("TERRAFORM_INSTALL_FAILED" in result.out) is (line == "SIT_MEMBERS 1")


_FIRST = "2" * 12
_NEW_TRUST = ("*get-role --role-name AccountAdmin*", f"arn:aws:iam::{MANAGEMENT}:root", "0")
_OLD_GONE = ("*get-role --role-name OrganizationAccountAccessRole*", "(NoSuchEntity)", "254")
_MOVED = ("*describe-organization*", MANAGEMENT, "0")


def _sit(*replies: tuple[str, str, str], typed_after: tuple[str, ...] = (), **fields: str) -> World:
    return World(**{"account": SIT, "typed": SIT, "master": _FIRST} | fields, typed_after=typed_after, replies=replies)


@pytest.mark.parametrize("script", sorted({*MEMBER_SCRIPTS, *FIRST_SCRIPTS}))
def test_scripts_for_other_accounts_keep_their_files_private(script: str) -> None:
    assert "\numask 077\n" in (SITTINGS / script).read_text(encoding="utf-8")


@pytest.mark.parametrize("script", sorted(MEMBER_SCRIPTS))
@pytest.mark.parametrize(
    ("fields", "line"),
    [
        ({"typed": OTHER}, "WRONG_ACCOUNT"),
        ({"typed": ""}, "WRONG_ACCOUNT"),
        ({"master": ""}, "ORGANIZATION_ABSENT"),
        ({"master": SIT}, "NOT_A_MEMBER_ACCOUNT"),
        ({"arn": f"arn:aws:sts::{SIT}:assumed-role/OrganizationAdmin/x"}, "ADMIN_CHAIN_ABSENT"),
    ],
)
def test_sit_scripts_stop_outside_sit(script: str, fields: dict[str, str], line: str, tmp_path: Path) -> None:
    result = run_sitting(script, _sit(**fields), tmp_path)
    assert result.code != 0 and line in result.out and "ACCOUNT_OK" not in result.out
    assert result.writes == []


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        ({"probe": "NoSuchEntity"}, "NEW_MANAGEMENT_ACCOUNT"),
        ({"probe": "Throttling"}, "WORKLOAD_CHECK_UNREADABLE"),
        ({"typed": MANAGEMENT}, "WRONG_ACCOUNT"),
        ({"master": MANAGEMENT}, "NOT_MANAGEMENT_ACCOUNT"),
        ({"arn": f"arn:aws:iam::{_FIRST}:user/x"}, "ADMIN_CHAIN_ABSENT"),
    ],
)
def test_release_stops_outside_the_first_organization(fields: dict[str, str], line: str, tmp_path: Path) -> None:
    world = World(**{"account": _FIRST, "typed": _FIRST, "master": _FIRST, "probe": "AccessDenied"} | fields)
    result = run_sitting("sit_release.sh", world, tmp_path)
    assert result.code != 0 and line in result.out and result.writes == []


def test_way_in_makes_a_role_only_the_new_operator_may_enter(tmp_path: Path) -> None:
    absent = ("*get-role --role-name AccountAdmin*", "(NoSuchEntity)", "254")
    result = run_sitting("sit_way_in.sh", _sit(absent, typed_after=(MANAGEMENT, MANAGEMENT)), tmp_path)
    assert result.code == 0 and "WAY_IN_MADE" in result.out and "OLD_WAY present" in result.out
    assert [c.split()[1] for c in result.writes] == ["create-role", "put-role-policy", "attach-role-policy"]
    assert all("--role-name AccountAdmin" in c for c in result.writes)
    assert MANAGEMENT not in result.out
    trust = json.loads((SITTINGS.parent / "policies" / "member_operator_trust.json.tftpl").read_text(encoding="utf-8"))
    assert trust["Statement"] == [
        {
            "Effect": "Allow",
            "Principal": {"AWS": "arn:aws:iam::${account_id}:root"},
            "Action": "sts:AssumeRole",
            "Condition": {
                "StringEquals": {"aws:PrincipalArn": "arn:aws:iam::${account_id}:user/org-admin-operator"},
                "Bool": {"aws:MultiFactorAuthPresent": "true"},
            },
        }
    ]
    assert '"Effect": "Deny", "Action": ["cloudtrail:StopLogging", "cloudtrail:DeleteTrail"]' in (
        SITTINGS / "sit_way_in.sh"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize("typed", [(MANAGEMENT, OTHER), ("", ""), ("123", "123"), (SIT, SIT), (_FIRST, _FIRST)])
def test_way_in_refuses_a_doubtful_number(typed: tuple[str, str], tmp_path: Path) -> None:
    result = run_sitting("sit_way_in.sh", _sit(typed_after=typed), tmp_path)
    assert result.code != 0 and "NEW_NUMBER_REJECTED" in result.out and result.writes == []


def test_check_names_who_manages_sit(tmp_path: Path) -> None:
    before = run_sitting("sit_check.sh", _sit(_NEW_TRUST), tmp_path / "a")
    after = run_sitting("sit_check.sh", _sit(_NEW_TRUST, _OLD_GONE, master=MANAGEMENT), tmp_path / "b")
    assert "MANAGED_BY first" in before.out and "OLD_WAY present" in before.out
    assert "MANAGED_BY new" in after.out and "OLD_WAY absent" in after.out
    assert before.writes == after.writes == []


def _handshake(sender: str, method: str = "") -> tuple[str, str, str]:
    return (
        "*list-handshakes-for-account*",
        f"h-12345678\\tarn:aws:organizations::{sender}:handshake/o-x/invite/h-12345678\\t{method}",
        "0",
    )


def test_accept_takes_only_the_trusted_senders_invitation(tmp_path: Path) -> None:
    foreign = run_sitting("sit_accept.sh", _sit(_NEW_TRUST, _handshake(OTHER)), tmp_path / "a")
    assert foreign.code != 0 and "INVITES_FROM_NEW 0" in foreign.out and foreign.writes == []
    first = ("*describe-organization*", _FIRST, "once")
    good = run_sitting("sit_accept.sh", _sit(_NEW_TRUST, _handshake(MANAGEMENT), first, _MOVED), tmp_path / "b")
    assert good.code == 0 and "ACCEPTED" in good.out and "MANAGED_BY new" in good.out
    assert good.writes == ["organizations accept-handshake --handshake-id h-12345678 --output text"]


def test_accept_asks_for_the_code_and_can_ask_for_a_new_one(tmp_path: Path) -> None:
    first = ("*describe-organization*", _FIRST, "once")
    replies = (_NEW_TRUST, _handshake(MANAGEMENT, "ONE_TIME_PASSCODE"), first, _MOVED)
    result = run_sitting("sit_accept.sh", _sit(*replies, typed_after=("", "123456")), tmp_path)
    assert result.code == 0 and "123456" not in result.out
    assert [c.split()[1] for c in result.writes if "skeleton" not in c] == ["resend-one-time-passcode", "accept-handshake"]
    assert "--one-time-passcode 123456" in result.writes[-1]


@pytest.mark.parametrize(
    ("reply", "typed", "resends", "line"),
    [
        (
            ("*resend-one-time-passcode*", "(OneTimePasscodeResendCooldownException)", "254"),
            ("", "123456"),
            1,
            "RESEND_FAILED",
        ),
        (("*resend-one-time-passcode*", "2", "0"), ("", "", "", ""), 3, "NO_CODES_LEFT"),
    ],
)
def test_accept_stops_on_a_refused_or_fourth_new_code(
    reply: tuple[str, str, str], typed: tuple[str, ...], resends: int, line: str, tmp_path: Path
) -> None:
    replies = (_NEW_TRUST, _handshake(MANAGEMENT, "ONE_TIME_PASSCODE"), reply)
    result = run_sitting("sit_accept.sh", _sit(*replies, typed_after=typed), tmp_path)
    assert result.code != 0 and line in result.out
    sent = [c for c in result.writes if "skeleton" not in c]
    assert sent == ["organizations resend-one-time-passcode --resource-id h-12345678 --output text"] * resends


def test_old_way_closes_only_after_the_move(tmp_path: Path) -> None:
    early = run_sitting("sit_close_old_way.sh", _sit(_NEW_TRUST), tmp_path / "a")
    assert early.code != 0 and "NOT_MOVED_YET" in early.out and early.writes == []
    policy = ("*list-attached-role-policies*", "arn:aws:iam::aws:policy/AdministratorAccess", "0")
    present = ("*get-role --role-name OrganizationAccountAccessRole*", "", "once")
    done = run_sitting("sit_close_old_way.sh", _sit(_NEW_TRUST, policy, present, _OLD_GONE, master=MANAGEMENT), tmp_path / "b")
    assert done.code == 0 and "OLD_WAY absent" in done.out
    assert [c.split()[1] for c in done.writes] == ["detach-role-policy", "delete-role"]
    assert all("OrganizationAccountAccessRole" in c for c in done.writes)


def _tree(parent: str, policies: str = "FullAWSAccess") -> tuple[tuple[str, str, str], ...]:
    return (
        ("*list-accounts*", SIT, "0"),
        ("*list-roots*", "r-1", "0"),
        ("*list-organizational-units*", "ou-1", "0"),
        ("*list-policies-for-target*", policies, "0"),
        ("*list-parents*", parent, "once"),
        ("*list-parents*", "r-1" if parent == "ou-1" else "ou-1", "0"),
    )


@pytest.mark.parametrize("probe", ["present", "AccessDenied"])
@pytest.mark.parametrize(("way", "parent", "line"), [("out", "ou-1", "SIT_PARENT root"), ("back", "r-1", "SIT_PARENT sit")])
def test_release_moves_sit_and_no_policy(way: str, parent: str, line: str, probe: str, tmp_path: Path) -> None:
    world = World(_FIRST, _FIRST, _FIRST, probe, args=(way,), replies=_tree(parent))
    result = run_sitting("sit_release.sh", world, tmp_path)
    assert result.code == 0 and line in result.out
    assert [c.split()[1] for c in result.writes] == ["move-account"]


def test_release_stops_when_the_root_carries_another_policy(tmp_path: Path) -> None:
    world = World(_FIRST, _FIRST, _FIRST, "AccessDenied", replies=_tree("ou-1", "FullAWSAccess\\tother"))
    result = run_sitting("sit_release.sh", world, tmp_path)
    assert result.code != 0 and "ROOT_POLICIES_DIFFER" in result.out and result.writes == []


_TFVARS = '{"Parameter": {"Version": 3, "Value": "alerts_email = \\\\"a@x.y\\\\"\\\\nsit_account_email = \\\\"s@x.y\\\\""}}'
_VALUE = ("*get-parameter*", _TFVARS, "0")


@pytest.mark.parametrize(
    ("made", "open_ids", "line", "sent"),
    [
        ("2020-01-01T00:00:00+00:00", "", "INVITE_SENT", True),
        ("2999-01-01T00:00:00+00:00", "", "TOO_EARLY until 2999-01-08", False),
        ("2020-01-01T00:00:00+00:00", "h-1", "INVITE_ALREADY_OPEN", False),
    ],
)
def test_invite_waits_seven_days_and_sends_one(made: str, open_ids: str, line: str, sent: bool, tmp_path: Path) -> None:
    replies = (("*list-handshakes*", open_ids, "0"), ("*list-accounts*", made, "0"), _VALUE)
    result = run_sitting("sit_invite.sh", World(replies=replies), tmp_path)
    assert line in result.out and "s@x.y" not in result.out
    assert result.writes == (
        ["organizations invite-account-to-organization --target Id=s@x.y,Type=EMAIL --output text"] if sent else []
    )


def test_invite_cancels_the_one_open_invitation(tmp_path: Path) -> None:
    world = World(args=("cancel",), replies=(("*list-handshakes*", "h-1", "0"),))
    result = run_sitting("sit_invite.sh", world, tmp_path)
    assert "INVITE_CANCELLED" in result.out
    assert result.writes == ["organizations cancel-handshake --handshake-id h-1 --output text"]


def test_detach_takes_one_policy_off_one_ou(tmp_path: Path) -> None:
    replies = (
        ("*list-roots*", "r-1", "0"),
        ("*list-organizational-units*", "ou-1", "0"),
        ("*list-policies-for-target*", "p-1", "once"),
        ("*list-policies-for-target*", "FullAWSAccess", "0"),
    )
    result = run_sitting("detach_policy.sh", World(replies=replies), tmp_path)
    assert result.code == 0 and "OU_POLICIES FullAWSAccess" in result.out
    assert result.writes == ["organizations detach-policy --policy-id p-1 --target-id ou-1 --output text"]


def test_tfvars_write_changes_one_name_and_prints_no_value(tmp_path: Path) -> None:
    replies = (_VALUE, ("*put-parameter*", "4", "0"))
    result = run_sitting("tfvars_write.sh", World(typed_after=("new@x.y", "new@x.y"), replies=replies), tmp_path)
    assert result.code == 0 and "TFVARS_VERSION 3 4" in result.out and "KEYS alerts_email sit_account_email" in result.out
    assert "x.y" not in result.out and len(result.writes) == 1


@pytest.mark.parametrize("typed", [("a", "b"), ('a"b', 'a"b'), ("", "")])
def test_tfvars_write_refuses_a_doubtful_value(typed: tuple[str, str], tmp_path: Path) -> None:
    result = run_sitting("tfvars_write.sh", World(typed_after=typed, replies=(_VALUE,)), tmp_path)
    assert result.code != 0 and "VALUE_REJECTED" in result.out and result.writes == []


@pytest.mark.parametrize("name", ["sit_account_id", "organization_id", "nothing_here", ""])
def test_tfvars_write_refuses_a_name_the_root_does_not_take(name: str, tmp_path: Path) -> None:
    result = run_sitting("tfvars_write.sh", World(args=(name,)), tmp_path)
    assert result.code != 0 and result.calls == []


@pytest.mark.parametrize(
    ("answer", "code", "line"),
    [
        ("An error occurred (AccessDeniedException) when calling", "254", "CHANGE_REFUSED AccessDeniedException"),
        (
            "An error occurred (AccessDeniedException) when calling the operation: denied (scp)",
            "254",
            "CHANGE_REFUSED AccessDeniedException",
        ),
        ("Unable to locate credentials (NoCredentials)", "253", "CHANGE_REFUSED \n"),
        ("", "0", "CHANGE_ALLOWED"),
    ],
)
def test_probe_asks_only_to_start_the_log(answer: str, code: str, line: str, tmp_path: Path) -> None:
    world = _sit(("*get-trail-status*", "True", "0"), ("*start-logging*", answer, code), master=MANAGEMENT)
    result = run_sitting("sit_log_probe.sh", world, tmp_path)
    assert "SIT_LOGGING True" in result.out and line in result.out and MANAGEMENT not in result.out
    assert (result.code == 0) is (code != "0")
    assert [c.split()[1] for c in result.writes] == ["start-logging"]


def test_log_check_reads_sits_files_and_the_refused_call(tmp_path: Path) -> None:
    replies = (
        ("*list-accounts*", SIT, "0"),
        ("*Organization.Id*", "o-x", "0"),
        (f"*list-objects-v2*AWSLogs/o-x/{SIT}/CloudTrail/*/2027/01/06/*", "2", "0"),
        ("*filter-log-events*StartLogging*", "1", "0"),
    )
    result = run_sitting("org_log_check.sh", World(replies=replies), tmp_path)
    assert result.code == 0 and "SIT_FILES 2" in result.out and "SIT_PROBE_LOGGED 1" in result.out
    assert SIT not in result.out and result.writes == []
    assert [c for c in result.calls if "filter-log-events" in c and "--output json" in c]


@pytest.mark.parametrize("when", ["", "2027-13-99T99:99:99Z", "__PROBE_AT__"])
def test_log_check_refuses_a_time_that_is_not_one(when: str, tmp_path: Path) -> None:
    result = run_sitting("org_log_check.sh", World(args=(when,)), tmp_path)
    assert result.code != 0 and "BLOCK_NOT_FILLED" in result.out and result.calls == []


def test_apply_reads_back_whether_the_trail_covers_the_organization() -> None:
    text = (SITTINGS / "apply.sh").read_text(encoding="utf-8")
    after = text[text.index("apply -input=false") :]
    kind = "aws cloudtrail get-trail --name agent-platform-org-security-trail --query Trail.IsOrganizationTrail --output text"
    assert f'echo "TRAIL_FOR_ORGANIZATION $({kind})"' in after
    assert "ROLE=$(aws iam get-role --role-name AWSServiceRoleForCloudTrail --query Role.RoleName --output text 2>&1)" in after
    for answer in ("AWSServiceRoleForCloudTrail) echo present", "*NoSuchEntity*) echo absent", "*) echo unreadable"):
        assert answer in after
