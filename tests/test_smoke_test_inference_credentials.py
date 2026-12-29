"""Unit tests for scripts/smoke_test_inference_credentials.py.

The contracts supply each role's parameter name and key variable; boto3 and the transport's cold start are patched,
so no network call is made and no key is real.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml
from botocore.exceptions import ClientError

from scripts import smoke_test_inference_credentials as smoke
from scripts.llm import tier_selection
from scripts.llm.litellm_cold_start import ColdStartResult
from scripts.llm.litellm_wire import CallRecord
from scripts.paths import use_project
from scripts.paths.roots import files
from scripts.settings import load
from scripts.settings.current_homes import current_home

ROLES = ("primary", "warm_fetched_escape_hatch")
VALUE = "smoke-test-sentinel-9876"
ROOT = Path(__file__).resolve().parents[1]


def _row(role: str) -> dict:
    _, config = tier_selection.load()
    return next(r for r in config["settings"] if r["id"] == f"ports.run_persona.litellm.api_key.{role}")


def _record(role: str) -> CallRecord:
    return CallRecord("p", role, "prov", "req/model", "served-x", "shape", "enabled", "high", 1, 1, 0, 0, None, 1, 5)


def _result(role: str, outcome: str, with_record: bool = True) -> ColdStartResult:
    return ColdStartResult(role, "assertion", outcome, _record(role) if with_record else None, "some detail")


def _client(value: str = VALUE) -> MagicMock:
    client = MagicMock()
    client.get_parameter.return_value = {"Parameter": {"Value": value}}
    return client


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "m"}}, "GetParameter")


def _run(role: str, client: MagicMock, cold: MagicMock | None = None, region: str | None = None) -> int:
    with (
        patch.object(smoke.boto3, "Session") as session,
        patch.object(smoke, "resolve_aws_profile", return_value=None),
        patch.object(smoke.litellm_transport, "cold_start_check", cold or MagicMock(return_value=_result(role, "asserted"))),
    ):
        session.return_value.client.return_value = client
        return smoke.run(role, region=region)


class TestSession:
    def test_a_given_session_is_used_and_the_profile_never_built(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = _client()
        session = MagicMock()
        session.client.return_value = client
        cold = MagicMock(return_value=_result("primary", "asserted"))
        with (
            patch.object(smoke.boto3, "Session", side_effect=AssertionError("profile session built")),
            patch.object(smoke, "_default_region", side_effect=AssertionError("region file read")),
            patch.object(smoke.litellm_transport, "cold_start_check", cold),
        ):
            assert smoke.run("primary", region="xx-test-1", session=session) == 0
        session.client.assert_called_once_with("ssm", region_name="xx-test-1")
        monkeypatch.delenv(_row("primary")["variable"], raising=False)

    @pytest.mark.parametrize("region", [None, ""])
    def test_a_session_without_a_region_fails_before_any_client_call(self, region: str | None) -> None:
        session = MagicMock()
        with patch.object(smoke, "_default_region", side_effect=AssertionError("region file read")):
            assert smoke.run("primary", region=region, session=session) == 1
        session.client.assert_not_called()

    def test_an_ssm_error_line_carries_the_code_and_no_message(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = MagicMock()
        client.get_parameter.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException", "Message": "arn:aws:iam::123:role/x"}}, "GetParameter"
        )
        assert _run("primary", client) == 1
        err = capsys.readouterr().err
        assert "SSM error (AccessDeniedException)" in err and "arn:aws" not in err


class TestParseArgs:
    def test_role_required_and_parsed(self) -> None:
        with pytest.raises(SystemExit):
            smoke._parse_args([])
        args = smoke._parse_args(["--role", "primary"])
        assert args.role == "primary" and args.region is None

    def test_removed_flags_are_gone(self) -> None:
        for flag in ("--provider", "--model", "--parameter-name"):
            with pytest.raises(SystemExit):
                smoke._parse_args(["--role", "primary", flag, "x"])


class TestRun:
    @pytest.mark.parametrize("role", ROLES)
    def test_pass_uses_the_contract_row(self, role: str, capsys: pytest.CaptureFixture[str], monkeypatch) -> None:
        row = _row(role)
        monkeypatch.delenv(row["variable"], raising=False)
        client, cold = _client(), MagicMock(return_value=_result(role, "asserted"))
        assert _run(role, client, cold) == 0
        client.get_parameter.assert_called_once_with(Name=current_home(row["id"]), WithDecryption=True)
        cold.assert_called_once_with(role)
        assert os.environ[row["variable"]] == VALUE
        out = capsys.readouterr()
        assert f"PASS [{role}] requested=req/model served=served-x assertion=asserted" in out.out
        assert VALUE not in out.out + out.err
        monkeypatch.delenv(row["variable"])

    def test_region_defaults_to_the_file_and_can_be_given(self) -> None:
        client = _client()
        with (
            patch.object(smoke.boto3, "Session") as session,
            patch.object(smoke, "resolve_aws_profile", return_value=None),
            patch.object(smoke.litellm_transport, "cold_start_check", return_value=_result("primary", "asserted")),
        ):
            session.return_value.client.return_value = client
            smoke.run("primary")
            smoke.run("primary", region="elsewhere-1")
        regions = [c.kwargs["region_name"] for c in session.return_value.client.call_args_list]
        assert regions == [load(ROOT, env={}).get("clouds.aws.region").value, "elsewhere-1"]
        assert smoke._default_region() == regions[0]

    @pytest.mark.parametrize("outcome", ["spent", "not_asserted", "not_applicable"])
    def test_not_asserted_outcomes_fail(self, outcome: str, capsys: pytest.CaptureFixture[str]) -> None:
        cold = MagicMock(return_value=_result("primary", outcome, with_record=False))
        assert _run("primary", _client(), cold) == 1
        assert f"FAIL [primary] assertion={outcome}" in capsys.readouterr().err

    @pytest.mark.parametrize(("code", "hint"), [("AccessDeniedException", "IAM grant"), ("ParameterNotFound", "not found")])
    def test_ssm_errors(self, code: str, hint: str, capsys: pytest.CaptureFixture[str]) -> None:
        client = MagicMock()
        client.get_parameter.side_effect = _client_error(code)
        assert _run("primary", client) == 1
        assert hint in capsys.readouterr().err

    def test_other_ssm_error_has_no_hint(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = MagicMock()
        client.get_parameter.side_effect = _client_error("Throttling")
        assert _run("primary", client) == 1
        assert "SSM error (Throttling)" in capsys.readouterr().err

    def test_empty_value(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert _run("primary", _client("")) == 1
        assert "empty value" in capsys.readouterr().err

    def test_transport_exception(self, capsys: pytest.CaptureFixture[str], monkeypatch) -> None:
        cold = MagicMock(side_effect=RuntimeError("boom"))
        assert _run("primary", _client(), cold) == 1
        err = capsys.readouterr().err
        assert "cold start raised RuntimeError" in err and "boom" not in err
        monkeypatch.delenv(_row("primary")["variable"], raising=False)

    def test_missing_row(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch.object(smoke.tier_selection, "load", return_value=({}, {"settings": []})):
            assert smoke.run("primary") == 1
        assert "contract load raised TierSelectionError" in capsys.readouterr().err

    def test_contract_load_error_returns_one(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch.object(smoke.tier_selection, "load", side_effect=FileNotFoundError("no contracts")):
            assert smoke.run("primary") == 1
        err = capsys.readouterr().err
        assert "FAIL [primary] contract load raised FileNotFoundError: no contracts" in err


class TestMain:
    def test_main_exits_with_run_code(self) -> None:
        with patch.object(smoke, "run", return_value=3) as fake, pytest.raises(SystemExit) as exc:
            smoke.main(["--role", "warm_fetched_escape_hatch", "--region", "r-1"])
        assert exc.value.code == 3
        fake.assert_called_once_with("warm_fetched_escape_hatch", region="r-1")


def test_the_parameter_name_comes_from_the_project_in_use(tmp_path: Path) -> None:
    settings = tmp_path / files().project_file
    settings.parent.mkdir(parents=True)
    settings.write_text("schema_version: 1\n", encoding="utf-8")
    homes = settings.parent / "settings/current_homes.yaml"
    homes.parent.mkdir()
    own = {f"ports.run_persona.litellm.api_key.{role}": {"current_home": f"/other/{role}"} for role in ROLES}
    homes.write_text(yaml.safe_dump({"current_homes": own}), encoding="utf-8")
    client = _client()
    with use_project(tmp_path), patch.dict(os.environ):
        assert _run("primary", client, region="xx-test-1") == 0
    client.get_parameter.assert_called_once_with(Name="/other/primary", WithDecryption=True)
