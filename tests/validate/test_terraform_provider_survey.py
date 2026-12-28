"""The provider survey step of the creds-free terraform gate (scripts/checks/_terraform.py, rec-6570)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from scripts.checks import _terraform
from scripts.checks.iam_tf import validate_github_settings_coverage as coverage

LABEL = "GitHub provider survey"
_ROW = {"id": "r", "scope": "repository", "setting": "github_repository", "state": "not_used"}
_RULESET = {"id": "s", "scope": "repository", "setting": "github_repository_ruleset", "state": "not_used"}


def _dump(*extra_types: str) -> str:
    types = {"github_repository": {"block": {}}, "github_repository_ruleset": {"block": {"attributes": {"repository": {}}}}}
    types |= {name: {"block": {"attributes": {"repository": {}}}} for name in extra_types}
    return json.dumps({"provider_schemas": {"p": {"resource_schemas": types}}})


def _gate(tmp_path: Path, dump: str, *, fail_on: str = "", init: str = "success") -> tuple[list[str], list[list[str]]]:
    """Run the gate for all roots; every command is faked except the survey module, which runs in this process."""
    for rel, text in (
        (coverage.LIST_PATH, yaml.safe_dump({"rows": [_ROW, _RULESET]})),
        (coverage.LOCK_PATH, 'provider "registry.terraform.io/integrations/github" {\n  version = "9.8.7"\n}\n'),
    ):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    calls: list[list[str]] = []

    def run(cmd: list[str], **_kwargs: object) -> MagicMock:
        if cmd[:3] == [_terraform._common.PYTHON, "-m", coverage.__name__]:
            try:
                return MagicMock(returncode=coverage.main(cmd[3:], tmp_path))
            except SystemExit as exc:
                print(exc)
                return MagicMock(returncode=1)
        config = Path(cmd[1].removeprefix("-chdir=")) / "main.tf.json"
        if not config.exists():
            return MagicMock(returncode=0)
        calls.append([*cmd[2:], config.read_text(encoding="utf-8")])
        return MagicMock(returncode=int(fail_on in cmd), stdout=dump, stderr="boom")

    failed: list[str] = []
    with (
        patch.object(_terraform.shutil, "which", return_value="terraform"),
        patch.object(_terraform, "_terraform_init_with_retry", return_value=init),
        patch.object(_terraform._common, "run", side_effect=run),
    ):
        _terraform.run_terraform_creds_free(failed)
    return failed, calls


def test_a_new_repository_type_turns_the_terraform_gate_red(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    failed, _ = _gate(tmp_path, _dump("github_repository_actions_policy"))
    assert failed == [LABEL]
    assert "new in this provider version: type github_repository_actions_policy" in capsys.readouterr().out


def test_a_matching_provider_passes_on_the_locked_version_without_network(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    failed, calls = _gate(tmp_path, _dump())
    assert failed == []
    init, schema = calls
    assert f"-plugin-dir={tmp_path}/terraform/github/.terraform/providers" in init
    assert json.loads(init[-1])["terraform"]["required_providers"]["github"]["version"] == "9.8.7"
    assert schema[:-1] == ["providers", "schema", "-json"]
    assert "integrations/github 9.8.7 matches" in capsys.readouterr().out


@pytest.mark.parametrize("step", ["init", "schema"])
def test_a_failed_command_fails_the_gate(tmp_path: Path, step: str, capsys: pytest.CaptureFixture[str]) -> None:
    failed, calls = _gate(tmp_path, _dump(), fail_on=step)
    assert failed == [LABEL]
    assert len(calls) == ["init", "schema"].index(step) + 1
    assert "boom" in capsys.readouterr().out


@pytest.mark.parametrize("outcome", ["proxy_blocked", "failed"])
def test_no_survey_without_the_roots_own_init(tmp_path: Path, outcome: str) -> None:
    assert _gate(tmp_path, _dump("github_repository_actions_policy"), init=outcome) == ([], [])
