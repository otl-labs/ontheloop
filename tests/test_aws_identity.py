"""Credential-free tests for scripts/aws_identity.py (mocked boto3, no network)."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, NoCredentialsError, ProfileNotFound

from scripts import aws_identity
from scripts.aws_profile import AdminProfileRefused, admin_profile_names
from scripts.ci.redaction_check import ACCOUNT_ID_SHAPE

FROZEN = ("AK", "SK", "TOK")
ROLE_ARN = "arn:aws:sts::acct:assumed-role/PlatformDev/session"


def _session_with_creds() -> MagicMock:
    session = MagicMock()
    frozen = MagicMock(access_key=FROZEN[0], secret_key=FROZEN[1], token=FROZEN[2])
    session.get_credentials.return_value.get_frozen_credentials.return_value = frozen
    return session


def test_identity_call_uses_profile_session() -> None:
    session = _session_with_creds()
    client = MagicMock()
    client.get_caller_identity.return_value = {"Arn": ROLE_ARN}
    session.client.return_value = client
    with (
        patch("boto3.Session", return_value=session) as session_cls,
        patch("boto3.client") as client_fn,
    ):
        assert aws_identity.caller_arn("agent_platform") == ROLE_ARN
    assert session_cls.call_args.kwargs == {"profile_name": "agent_platform"}
    client_fn.assert_not_called()
    assert session.client.call_args.args == ("sts",)
    assert session.client.call_args.kwargs == {"config": aws_identity._identity_config()}


def test_profile_none_uses_default_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "ci-key")
    session = _session_with_creds()
    client = MagicMock()
    client.get_caller_identity.return_value = {"Arn": ROLE_ARN}
    session.client.return_value = client
    with patch("boto3.Session", return_value=session) as session_cls:
        aws_identity.caller_arn(None)
    assert session_cls.call_args.kwargs == {"profile_name": None}


def test_no_credentials_raises() -> None:
    session = MagicMock()
    session.get_credentials.return_value = None
    with patch("boto3.Session", return_value=session):
        with pytest.raises(RuntimeError):
            aws_identity.caller_arn("agent_platform")


def test_cli_masks_account_id(capsys: pytest.CaptureFixture[str]) -> None:
    account = str(10**11 + 7)
    full = f"arn:aws:sts::{account}:assumed-role/PlatformDev/session"
    with patch.object(aws_identity, "caller_arn", return_value=full) as fn:
        assert aws_identity.main(["caller-arn", "--profile", "agent_platform"]) == 0
    fn.assert_called_once_with("agent_platform")
    out = capsys.readouterr()
    assert out.out.strip() == "arn:aws:sts::[ACCOUNT_ID]:assumed-role/PlatformDev/session"
    assert "assumed-role/PlatformDev/" in out.out
    assert not ACCOUNT_ID_SHAPE.search(out.out)
    assert out.err == ""


def test_cli_client_error_prints_code_only(capsys: pytest.CaptureFixture[str]) -> None:
    err = ClientError(
        {"Error": {"Code": "InvalidClientTokenId", "Message": "arn:aws:iam::acct:user/x SECRETVALUE"}},
        "GetCallerIdentity",
    )
    with patch.object(aws_identity, "caller_arn", side_effect=err):
        assert aws_identity.main(["caller-arn"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.strip() == "caller-arn failed: ClientError InvalidClientTokenId"
    assert "SECRETVALUE" not in out.err
    assert "acct" not in out.err


def test_cli_generic_error_prints_type_only(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(aws_identity, "caller_arn", side_effect=ValueError("secret detail")):
        assert aws_identity.main(["caller-arn"]) == 1
    assert capsys.readouterr().err.strip() == "caller-arn failed: ValueError"


def test_identity_config_is_bounded() -> None:
    cfg = aws_identity._identity_config()
    assert cfg.connect_timeout == 5
    assert cfg.read_timeout == 10
    assert cfg.retries == {"max_attempts": 2}


def test_probe_asks_sts_with_the_resolved_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aws_identity, "resolve_aws_profile", lambda: "someone")
    with patch("boto3.Session") as session_cls:
        aws_identity.probe_credentials()
    session_cls.assert_called_once_with(profile_name="someone")
    session_cls.return_value.client.assert_called_once_with("sts", region_name="eu-west-2")
    session_cls.return_value.client.return_value.get_caller_identity.assert_called_once_with()


@pytest.mark.parametrize(
    ("exc", "unavailable"),
    [
        (ClientError({"Error": {"Code": "ExpiredToken"}}, "GetCallerIdentity"), True),
        (ClientError({"Error": {"Code": "AccessDenied", "Message": "no credentials"}}, "GetCallerIdentity"), False),
        (NoCredentialsError(), True),
        (ProfileNotFound(profile="absent"), True),
        (RuntimeError("Token has expired"), True),
        (RuntimeError("boom"), False),
    ],
)
def test_only_missing_credentials_read_as_unavailable(exc: Exception, unavailable: bool) -> None:
    assert aws_identity.is_credentials_unavailable(exc) is unavailable


def test_classifier_reads_the_message_without_botocore() -> None:
    with patch.dict(sys.modules, {"botocore": None, "botocore.exceptions": None}):
        assert aws_identity.is_credentials_unavailable(RuntimeError("Token has expired")) is True
        assert aws_identity.is_credentials_unavailable(RuntimeError("boom")) is False


def test_profile_name_prints_the_resolved_name(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    monkeypatch.setenv("AWS_PROFILE", "someone")
    assert aws_identity.main(["profile-name"]) == 0
    assert capsys.readouterr().out == "someone\n"


def test_profile_name_non_admin_refuses_an_admin_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    for admin in [name for listed in admin_profile_names() for name in (listed, f"{listed}\n")]:
        monkeypatch.setenv("AWS_PROFILE", admin)
        assert aws_identity.main(["profile-name", "--non-admin"]) == 1
        out = capsys.readouterr()
        assert out.out == ""
        assert "AdminProfileRefused" in out.err and admin not in out.err
    monkeypatch.setenv("AWS_PROFILE", "someone")
    assert aws_identity.main(["profile-name", "--non-admin"]) == 0
    assert capsys.readouterr().out == "someone\n"


def test_profile_name_none_prints_an_empty_line(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(aws_identity, "resolve_aws_profile", return_value=None):
        assert aws_identity.main(["profile-name"]) == 0
    assert capsys.readouterr().out == "\n"


def test_profile_name_failure_prints_the_class_only(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(aws_identity, "resolve_aws_profile", side_effect=AdminProfileRefused("secretname")):
        assert aws_identity.main(["profile-name"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == "profile-name failed: AdminProfileRefused\n"
