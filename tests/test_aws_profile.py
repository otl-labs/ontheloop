"""Tests for scripts.aws_profile.resolve_aws_profile.

The helper decides between a named ~/.aws/config profile (local / web dev) and
the boto3 default credential chain (Lambda execution role; GitHub-hosted OIDC
runner, which exports AWS_ACCESS_KEY_ID into the environment).
"""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

from scripts import aws_profile
from scripts.aws_profile import (
    AdminProfileRefused,
    ProfileUnavailable,
    admin_profile_names,
    configured_profile,
    pinned_profile,
    resolve_aws_profile,
)
from scripts.settings import SettingsError
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

_CREDENTIAL_ENV_KEYS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_LAMBDA_FUNCTION_NAME",
    "AWS_PROFILE",
    "AWS_CONFIG_FILE",
    "OTL_AWS_PROFILE",
    "OTL_PROJECT_ROOT",
)


def _env(**overrides: str) -> dict[str, str]:
    """A copy of os.environ with the credential-signal keys cleared, the shared config emptied, plus overrides."""
    base = dict(os.environ)
    for key in _CREDENTIAL_ENV_KEYS:
        base.pop(key, None)
    base["AWS_CONFIG_FILE"] = os.devnull
    base.update(overrides)
    return base


def test_returns_none_when_oidc_env_credentials_present():
    with mock.patch.dict(os.environ, _env(AWS_ACCESS_KEY_ID="AKIAEXAMPLE"), clear=True):
        assert resolve_aws_profile(default="agent_platform") is None


def test_returns_none_in_lambda():
    with mock.patch.dict(os.environ, _env(AWS_LAMBDA_FUNCTION_NAME="some-fn"), clear=True):
        assert resolve_aws_profile(default="agent_platform") is None


def test_returns_named_default_when_no_env_credentials():
    with mock.patch.dict(os.environ, _env(), clear=True):
        assert resolve_aws_profile(default="agent_platform") == "agent_platform"


def test_aws_profile_env_takes_precedence_locally():
    with mock.patch.dict(os.environ, _env(AWS_PROFILE="custom-profile"), clear=True):
        assert resolve_aws_profile(default="agent_platform") == "custom-profile"


def test_explicit_override_used_locally():
    with mock.patch.dict(os.environ, _env(), clear=True):
        assert resolve_aws_profile("explicit-profile", default="agent_platform") == "explicit-profile"


def test_env_credentials_short_circuit_explicit_override():
    # On a hosted runner a named profile does not exist; ambient env creds must win
    # even if a caller passes an explicit profile.
    with mock.patch.dict(os.environ, _env(AWS_ACCESS_KEY_ID="AKIAEXAMPLE"), clear=True):
        assert resolve_aws_profile("explicit-profile", default="agent_platform") is None


_SELF_SUFFICIENT = "[profile agent_platform]\nregion = eu-west-2\ncredential_process = /x/placeholder\n"


def _with_config(tmp_path, text: str | None, **overrides: str) -> dict[str, str]:
    path = tmp_path / "config"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    return _env(AWS_CONFIG_FILE=str(path), **overrides)


def test_returns_none_when_oidc_env_credentials_present_with_host_config(tmp_path):
    """_env shields the host's shared config: a self-sufficient HOME profile cannot leak into the OIDC case."""
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".aws" / "config").write_text(_SELF_SUFFICIENT, encoding="utf-8")
    with mock.patch.dict(os.environ, _env(HOME=str(tmp_path), AWS_ACCESS_KEY_ID="AKIAEXAMPLE"), clear=True):
        assert resolve_aws_profile(default="agent_platform") is None


def test_proxy_placeholder_env_credentials_keep_a_self_sufficient_profile(tmp_path):
    for akid in ("proxy-injected", "any-other-placeholder"):
        with mock.patch.dict(os.environ, _with_config(tmp_path, _SELF_SUFFICIENT, AWS_ACCESS_KEY_ID=akid), clear=True):
            assert resolve_aws_profile() == "agent_platform"
            assert resolve_aws_profile("agent_platform") == "agent_platform"


def test_env_credentials_with_a_profile_lacking_credential_process_use_the_default_chain(tmp_path):
    for text in (
        None,
        "[profile other]\ncredential_process = /x\n",
        "[profile agent_platform]\nregion = eu-west-2\n",
        "not ini [",
    ):
        with mock.patch.dict(os.environ, _with_config(tmp_path, text, AWS_ACCESS_KEY_ID="AKIAEXAMPLE"), clear=True):
            assert resolve_aws_profile() is None


def test_lambda_never_takes_a_profile_even_with_a_config(tmp_path):
    with mock.patch.dict(os.environ, _with_config(tmp_path, _SELF_SUFFICIENT, AWS_LAMBDA_FUNCTION_NAME="fn"), clear=True):
        assert resolve_aws_profile() is None


def test_name_precedence_is_checked_against_the_config_under_env_credentials(tmp_path):
    text = _SELF_SUFFICIENT + "[profile custom]\ncredential_process = /y\n[default]\ncredential_process = /z\n"
    env = _with_config(tmp_path, text, AWS_ACCESS_KEY_ID="proxy-injected", AWS_PROFILE="custom")
    with mock.patch.dict(os.environ, env, clear=True):
        assert resolve_aws_profile() == "custom"
        assert resolve_aws_profile("agent_platform") == "agent_platform"
        assert resolve_aws_profile("absent") is None
    with mock.patch.dict(os.environ, _with_config(tmp_path, text, AWS_ACCESS_KEY_ID="proxy-injected"), clear=True):
        assert resolve_aws_profile(default="default") == "default"


def test_config_defaults_to_the_home_file_and_an_unreadable_path_counts_as_absent(tmp_path):
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".aws" / "config").write_text(_SELF_SUFFICIENT, encoding="utf-8")
    env = _env(HOME=str(tmp_path), AWS_ACCESS_KEY_ID="proxy-injected")
    env.pop("AWS_CONFIG_FILE", None)
    with mock.patch.dict(os.environ, env, clear=True):
        assert resolve_aws_profile() == "agent_platform"
    with mock.patch.dict(os.environ, _env(AWS_CONFIG_FILE=str(tmp_path), AWS_ACCESS_KEY_ID="proxy-injected"), clear=True):
        assert resolve_aws_profile() is None


def _project(root: Path, profile: str | None = "from_setting") -> None:
    aws = "{}" if profile is None else f"{{profile: '{profile}'}}"
    (root / "ontheloop" / "project.yaml").write_text(f"schema_version: 1\nclouds: {{aws: {aws}}}\n", encoding="utf-8")


def test_profile_name_comes_from_the_setting(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project)
    with mock.patch.dict(os.environ, _env(), clear=True):
        assert resolve_aws_profile() == "from_setting"
        assert configured_profile() == "from_setting"


def test_explicit_and_aws_profile_beat_the_setting(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project)
    with mock.patch.dict(os.environ, _env(AWS_PROFILE="ambient"), clear=True):
        assert resolve_aws_profile() == "ambient"
        assert resolve_aws_profile("explicit-profile") == "explicit-profile"


def test_unset_setting_means_the_default_chain(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project, None)
    with mock.patch.dict(os.environ, _env(), clear=True):
        assert resolve_aws_profile() is None


def test_empty_setting_means_the_default_chain(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project, " ")
    with mock.patch.dict(os.environ, _env(), clear=True):
        assert configured_profile() is None
        assert resolve_aws_profile() is None


def test_default_none_reads_no_setting(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project)
    with mock.patch.dict(os.environ, _env(), clear=True):
        assert resolve_aws_profile(default=None) is None


@pytest.mark.parametrize("layer", ["project_file", "clone_file", "override_variable"])
def test_admin_name_from_a_settings_layer_is_refused(fixture_project: Path, layer: str) -> None:  # noqa: F811
    admin = admin_profile_names()[0]
    _project(fixture_project, admin if layer == "project_file" else "from_setting")
    extra = {}
    if layer == "clone_file":
        clone = fixture_project / "ontheloop" / ".local" / "config.yaml"
        clone.parent.mkdir(parents=True)
        clone.write_text(f"schema_version: 1\nclouds: {{aws: {{profile: ' {admin} '}}}}\n", encoding="utf-8")
    if layer == "override_variable":
        extra["OTL_AWS_PROFILE"] = admin
    with mock.patch.dict(os.environ, _env(**extra), clear=True):
        for call in (resolve_aws_profile, pinned_profile):
            with pytest.raises(AdminProfileRefused, match=layer):
                call()
    with mock.patch.dict(os.environ, _env(AWS_ACCESS_KEY_ID="AKIAEXAMPLE", **extra), clear=True):
        with pytest.raises(AdminProfileRefused):
            resolve_aws_profile()


def test_admin_name_in_aws_profile_is_returned(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project)
    admin = admin_profile_names()[0]
    with mock.patch.dict(os.environ, _env(AWS_PROFILE=admin), clear=True):
        assert resolve_aws_profile() == admin
        assert resolve_aws_profile(admin) == admin


@pytest.mark.parametrize("text", ["gate: {}\n", "gate: {admin_profiles: []}\n", "- not a mapping\n"])
def test_admin_list_that_cannot_be_read_is_loud(tmp_path: Path, text: str) -> None:
    contract = tmp_path / "protected-actions.yaml"
    contract.write_text(text, encoding="utf-8")
    with mock.patch("scripts.paths.contract_schema", return_value=contract):
        with pytest.raises(ValueError, match="admin_profiles"):
            admin_profile_names()


def test_settings_errors_are_loud_without_env_credentials(fixture_project: Path) -> None:  # noqa: F811
    (fixture_project / "ontheloop" / "project.yaml").write_text("schema_version: 1\nnot_a_key: 1\n", encoding="utf-8")
    with mock.patch.dict(os.environ, _env(), clear=True):
        with pytest.raises(SettingsError):
            resolve_aws_profile()
        with pytest.raises(SettingsError):
            pinned_profile()


def test_settings_errors_fall_to_the_default_chain_under_env_credentials(fixture_project: Path) -> None:  # noqa: F811
    (fixture_project / "ontheloop" / "project.yaml").write_text("schema_version: 1\nnot_a_key: 1\n", encoding="utf-8")
    with mock.patch.dict(os.environ, _env(AWS_ACCESS_KEY_ID="AKIAEXAMPLE"), clear=True):
        assert resolve_aws_profile() is None
        assert pinned_profile() is None


def test_lambda_never_loads_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "scripts.settings", None)
    with mock.patch.dict(os.environ, _env(AWS_LAMBDA_FUNCTION_NAME="some-fn"), clear=True):
        assert resolve_aws_profile() is None
        assert pinned_profile() is None


def test_no_module_top_import_of_the_settings_loader() -> None:
    tree = ast.parse(Path(aws_profile.__file__).read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names += [f"{node.module}.{a.name}" for a in node.names] + [str(node.module)]
    banned = ("scripts.settings", "scripts.paths", "yaml")
    assert not [n for n in names if n in banned or n.startswith(tuple(f"{b}." for b in banned))]


def test_pinned_profile_ignores_aws_profile(fixture_project: Path, tmp_path: Path) -> None:  # noqa: F811
    _project(fixture_project)
    admin = admin_profile_names()[0]
    with mock.patch.dict(os.environ, _env(AWS_PROFILE=admin), clear=True):
        assert pinned_profile() == "from_setting"
    text = "[profile from_setting]\ncredential_process = /x\n"
    env = _with_config(tmp_path, text, AWS_ACCESS_KEY_ID="proxy-injected", AWS_PROFILE=admin)
    with mock.patch.dict(os.environ, env, clear=True):
        assert pinned_profile() == "from_setting"


def test_pinned_profile_unset_raises_without_env_credentials(fixture_project: Path) -> None:  # noqa: F811
    _project(fixture_project, None)
    with mock.patch.dict(os.environ, _env(), clear=True):
        with pytest.raises(ProfileUnavailable):
            pinned_profile()
    with mock.patch.dict(os.environ, _env(AWS_ACCESS_KEY_ID="AKIAEXAMPLE"), clear=True):
        assert pinned_profile() is None
