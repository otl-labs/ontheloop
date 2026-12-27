"""make_client pins the capture writer client to the configured profile whatever AWS_PROFILE names."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from scripts.aws_profile import admin_profile_names
from scripts.telemetry_capture import __main__ as cli
from scripts.telemetry_capture import read_route, transport, verify
from scripts.telemetry_capture.runner import PassResult
from scripts.telemetry_capture.transport import Budget
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

URL = "https://abc.lambda-url.eu-west-2.on.aws"


def _fake_boto(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    class Session:
        def __init__(self, botocore_session: Any, profile_name: Any) -> None:
            seen["profile"] = profile_name

        def get_credentials(self) -> Any:
            return types.SimpleNamespace(get_frozen_credentials=lambda: object())

        def client(self, name: str, region_name: str) -> Any:
            return types.SimpleNamespace(get_parameter=lambda **kw: {"Parameter": {"Value": URL}})

    class Config:
        def __init__(self, **kw: Any) -> None:
            self.kw = kw

    class Core:
        def set_default_client_config(self, config: Any) -> None:
            return None

    class SigV4Auth:
        def __init__(self, creds: Any, service: str, region: str) -> None:
            return None

    modules = {
        "boto3": types.SimpleNamespace(Session=Session),
        "botocore.session": types.SimpleNamespace(get_session=Core),
        "botocore.auth": types.SimpleNamespace(SigV4Auth=SigV4Auth),
        "botocore.awsrequest": types.SimpleNamespace(AWSRequest=object),
        "botocore.config": types.SimpleNamespace(Config=Config),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return seen


def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("AWS_ACCESS_KEY_ID", "AWS_LAMBDA_FUNCTION_NAME", "AWS_PROFILE", "OTL_AWS_PROFILE", "OTL_PROJECT_ROOT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)


def _project(root: Path, profile: str | None) -> None:
    aws = "{}" if profile is None else f"{{profile: {profile}}}"
    (root / "ontheloop" / "project.yaml").write_text(f"schema_version: 1\nclouds: {{aws: {aws}}}\n", encoding="utf-8")


class TestCaptureSignsAsPlatformDev:
    def test_admin_ambient_profile_is_not_honoured(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fixture_project: Path,  # noqa: F811
    ) -> None:
        _clean_env(monkeypatch)
        _project(fixture_project, "agent_platform")
        monkeypatch.setenv("AWS_PROFILE", "agent_platform_admin")
        seen = _fake_boto(monkeypatch)
        transport.make_client({}, None, Budget.start(10.0))
        assert seen["profile"] == "agent_platform"

    def test_environment_keys_keep_the_ambient_chain(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "k")
        monkeypatch.setenv("AWS_PROFILE", "agent_platform_admin")
        seen = _fake_boto(monkeypatch)
        transport.make_client({}, None, Budget.start(10.0))
        assert seen["profile"] is None

    def test_capture_pins_the_configured_profile(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fixture_project: Path,  # noqa: F811
    ) -> None:
        _clean_env(monkeypatch)
        _project(fixture_project, "from_setting")
        monkeypatch.setenv("AWS_PROFILE", admin_profile_names()[0])
        seen = _fake_boto(monkeypatch)
        transport.make_client({}, None, Budget.start(10.0))
        assert seen["profile"] == "from_setting"

    @pytest.mark.parametrize("case", ["unset", "admin", "no_project"])
    def test_unset_or_admin_setting_is_a_credential_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fixture_project: Path,  # noqa: F811
        tmp_path: Path,
        case: str,
    ) -> None:
        _clean_env(monkeypatch)
        _project(fixture_project, admin_profile_names()[0] if case == "admin" else None)
        if case == "no_project":
            (fixture_project / "ontheloop" / "project.yaml").unlink()
        seen = _fake_boto(monkeypatch)
        with pytest.raises(transport.CaptureUnavailable) as raised:
            transport.make_client({}, None, Budget.start(10.0))
        assert raised.value.reason == "credential_error"
        assert "profile" not in seen

    def test_environment_credentials_without_a_project_keep_the_default_chain(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fixture_project: Path,  # noqa: F811
    ) -> None:
        _clean_env(monkeypatch)
        (fixture_project / "ontheloop" / "project.yaml").unlink()
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "k")
        seen = _fake_boto(monkeypatch)
        transport.make_client({}, None, Budget.start(10.0))
        assert seen["profile"] is None


def _probe_boto(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """A boto3 whose Session takes a profile alone, as the credential check calls it; returns the profiles it was given."""
    seen: list[Any] = []

    class Session:
        def __init__(self, profile_name: Any) -> None:
            seen.append(profile_name)

        def get_credentials(self) -> Any:
            return types.SimpleNamespace(get_frozen_credentials=lambda: object())

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=Session))
    return seen


def test_credentials_check_uses_the_pinned_profile(monkeypatch: pytest.MonkeyPatch, fixture_project: Path) -> None:  # noqa: F811
    _clean_env(monkeypatch)
    _project(fixture_project, "from_setting")
    monkeypatch.setenv("AWS_PROFILE", admin_profile_names()[0])
    seen = _probe_boto(monkeypatch)
    assert verify.credentials_available() is True and seen == ["from_setting"]


@pytest.mark.parametrize("keys", [False, True])
def test_an_unset_setting_is_no_credentials_unless_the_environment_has_keys(
    monkeypatch: pytest.MonkeyPatch,
    fixture_project: Path,  # noqa: F811
    keys: bool,
) -> None:
    _clean_env(monkeypatch)
    _project(fixture_project, None)
    monkeypatch.setenv("AWS_PROFILE", "stray")
    if keys:
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "k")
    seen = _probe_boto(monkeypatch)
    assert verify.credentials_available() is keys and seen == ([None] if keys else [])


@pytest.mark.parametrize("command", ["run", "verify"])
@pytest.mark.parametrize("setting", ["from_setting", None, admin_profile_names()[0]])
def test_the_default_reader_signs_as_the_profile_the_check_tests(
    monkeypatch: pytest.MonkeyPatch,
    fixture_project: Path,  # noqa: F811
    command: str,
    setting: str | None,
) -> None:
    _clean_env(monkeypatch)
    _project(fixture_project, setting)
    monkeypatch.setenv("AWS_PROFILE", "stray")
    built: list[Any] = []
    result = verify.VerifyResult(status="no_credentials", trigger="detached")
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: built.append(profile))
    monkeypatch.setattr(verify, "run_verify", lambda *a, **kw: result)
    monkeypatch.setattr(cli, "run_pass", lambda *a, **kw: PassResult("sent", {"verify_due": True}))
    argv = {
        "run": ["run", "--event", "Stop", "--transcript", "/t/s.jsonl", "--session-id", "s"],
        "verify": ["verify", "--tree", "/t/s.jsonl"],
    }
    cli.main(argv[command], env={}, out=lambda line: None)
    assert built == [setting if setting == "from_setting" else None]
