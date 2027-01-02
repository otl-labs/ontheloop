"""Mirror tests for scripts/settings/loader.py (rec-5581, rec-5133): precedence, narrowed layers, lazy requiredness."""

from __future__ import annotations

import ast
import logging
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from scripts.paths import roots
from scripts.settings import SettingsError, load
from scripts.settings.schema import Row, Schema, load_schema
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import make_fixture_project

REPO = Path(__file__).resolve().parents[2]
_SCHEMA_VERSION = "schema_version: 1\n"
_ALL = {"local": ("project_file",), "ci": ("project_file",), "cloud": ("project_file",)}


def _live() -> Schema:
    return load_schema(REPO)


def _live_default(key: str) -> object:
    row = load_schema(roots.release_root()).row_for_key(key)
    assert row is not None
    return row.default_local


def _fixture_schema(*rows: Row) -> Schema:
    live = _live()
    return replace(live, rows=(*live.rows, *rows))


def _row(row_id: str, row_type: Any, variable: str | None, local: Any, cloud: Any) -> Row:
    return Row(row_id, "project", row_type, _ALL, variable, local, cloud, None, "always")


def _project(root: Path, text: str) -> None:
    (root / "ontheloop" / "project.yaml").write_text(_SCHEMA_VERSION + text, encoding="utf-8")


def _clone(root: Path, text: str) -> None:
    target = root / "ontheloop" / ".local" / "config.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_SCHEMA_VERSION + text, encoding="utf-8")


def test_precedence_flag_over_env_over_file(fixture_project: Path) -> None:  # noqa: F811
    row = _row("fixture.setting", "string", "OTL_FIXTURE_SETTING", "built_in", "built_in")
    schema = _fixture_schema(row)
    _project(fixture_project, "fixture: {setting: from_project}\n")
    _clone(fixture_project, "fixture: {setting: from_clone}\n")
    env = {"OTL_FIXTURE_SETTING": "from_env"}
    flags = {"fixture.setting": "from_flag"}
    got = load(flags=flags, env=env, schema=schema).get("fixture.setting")
    assert (got.value, got.layer, got.source) == ("from_flag", "flag", "fixture.setting")
    got = load(env=env, schema=schema).get("fixture.setting")
    assert (got.value, got.layer, got.source) == ("from_env", "override_variable", "OTL_FIXTURE_SETTING")
    got = load(env={}, schema=schema).get("fixture.setting")
    assert (got.value, got.layer) == ("from_clone", "clone_file")
    assert got.source.endswith("ontheloop/.local/config.yaml")
    (fixture_project / "ontheloop" / ".local" / "config.yaml").unlink()
    got = load(env={}, schema=schema).get("fixture.setting")
    assert (got.value, got.layer) == ("from_project", "project_file")
    assert got.source.endswith("ontheloop/project.yaml")
    _project(fixture_project, "")
    got = load(env={}, schema=schema).get("fixture.setting")
    assert (got.value, got.layer, got.source) == ("built_in", "built_in_default", "registry")

    key = "ports.ops_verbs.function_url.transport"
    var = {"OTL_OPS_VERBS_TRANSPORT": "execute_api"}
    assert load(flags={key: "function_url"}, env=var).get(key).layer == "flag"
    assert load(env=var).get(key).layer == "override_variable"
    _clone(fixture_project, "ports: {ops_verbs: {function_url: {transport: function_url}}}\n")
    assert load(env={}).get(key).layer == "clone_file"
    (fixture_project / "ontheloop" / ".local" / "config.yaml").unlink()
    got = load(env={}).get(key)
    assert (got.value, got.layer) == ("function_url", "built_in_default")

    advisory = "gates.plan_critic.advisory_runs"
    assert load(env={}).get(advisory).layer == "built_in_default"
    _project(fixture_project, "gates: {plan_critic: {advisory_runs: disabled}}\n")
    got = load(env={}).get(advisory)
    assert (got.value, got.layer) == ("disabled", "project_file")


def test_gate_rows_skip_flag_env_and_clone_layers(fixture_project: Path) -> None:  # noqa: F811
    key = "gates.plan_critic.verdict_source"
    with pytest.raises(SettingsError, match="flag gates.plan_critic.verdict_source"):
        load(flags={key: "actions"}, env={})
    with pytest.raises(SettingsError, match="flag gates.verdict_app.app_id"):
        load(flags={"gates.verdict_app.app_id": 1}, env={})
    _clone(fixture_project, "gates: {plan_critic: {verdict_source: actions}}\n")
    with pytest.raises(SettingsError, match="gates.plan_critic.verdict_source: its layers .* exclude clone_file"):
        load(env={})
    (fixture_project / "ontheloop" / ".local" / "config.yaml").unlink()
    _project(fixture_project, "gates: {plan_critic: {verdict_source: actions}}\n")
    got = load(env={}).get(key)
    assert (got.value, got.layer) == ("actions", "project_file")
    _project(fixture_project, "")
    got = load(env={}).get(key)
    assert (got.value, got.layer) == (_live_default(key), "built_in_default")


def test_missing_setting_fails_on_access_only(fixture_project: Path) -> None:  # noqa: F811
    settings = load(env={})
    with pytest.raises(SettingsError) as excinfo:
        settings.get("clouds.aws.region")
    message = str(excinfo.value)
    assert "clouds.aws.region" in message and "ontheloop/project.yaml" in message and "cloud aws is not selected" in message
    _project(fixture_project, "clouds: {aws: {}}\n")
    with pytest.raises(SettingsError, match="it is required because cloud aws is selected"):
        load(env={}).get("clouds.aws.region")
    _project(fixture_project, "clouds:\n  aws:\n")
    with pytest.raises(SettingsError, match=r"use `aws: \{\}`"):
        load(env={})
    _project(fixture_project, "clouds: {aws: {region: eu-west-2}}\n")
    assert load(env={}).get("clouds.aws.region").value == "eu-west-2"
    assert load(env={}).get("gates.plan_critic.verdict_source").layer == "built_in_default"


def test_env_override_coerced_by_type(fixture_project: Path) -> None:  # noqa: F811
    schema = _fixture_schema(
        _row("fixture.count", "integer", "OTL_FIXTURE_COUNT", 3, 3),
        _row("fixture.on", "boolean", "OTL_FIXTURE_ON", False, False),
    )
    got = load(env={"OTL_FIXTURE_COUNT": "-42", "OTL_FIXTURE_ON": "1"}, schema=schema)
    assert got.get("fixture.count").value == -42 and got.get("fixture.on").value is True
    assert load(env={"OTL_FIXTURE_ON": "false"}, schema=schema).get("fixture.on").value is False
    with pytest.raises(SettingsError, match="variable OTL_FIXTURE_COUNT"):
        load(env={"OTL_FIXTURE_COUNT": "4x"}, schema=schema).get("fixture.count")
    with pytest.raises(SettingsError, match="variable OTL_FIXTURE_ON"):
        load(env={"OTL_FIXTURE_ON": "yes"}, schema=schema).get("fixture.on")
    key = "ports.ops_verbs.function_url.transport"
    with pytest.raises(SettingsError, match="variable OTL_OPS_VERBS_TRANSPORT"):
        load(env={"OTL_OPS_VERBS_TRANSPORT": "carrier_pigeon"}).get(key)
    with pytest.raises(SettingsError, match=f"flag {key}"):
        load(flags={key: "carrier_pigeon"}, env={}).get(key)
    assert load(env={"OTL_FIXTURE_COUNT": ""}, schema=schema).get("fixture.count").layer == "built_in_default"


def test_substrate_selects_defaults(fixture_project: Path) -> None:  # noqa: F811
    schema = _fixture_schema(_row("fixture.setting", "string", None, "local_default", "cloud_default"))
    assert load(env={}, schema=schema, substrate="local").get("fixture.setting").value == "local_default"
    assert load(env={}, schema=schema, substrate="ci").get("fixture.setting").value == "local_default"
    assert load(env={}, schema=schema, substrate="cloud").get("fixture.setting").value == "cloud_default"
    with pytest.raises(SettingsError, match="substrate"):
        load(env={}, schema=schema, substrate="mars")


@pytest.mark.parametrize(
    ("project_text", "needle"),
    [
        ("not_a_setting: 1\n", "not_a_setting: unknown key"),
        ("schema_version: 1\nschema_version: 1\n", "duplicate key"),
        ("clouds: {aws: {region: 5}}\n", "clouds.aws.region: must be a string"),
    ],
)
def test_load_fails_on_any_structural_finding(
    fixture_project: Path,
    project_text: str,
    needle: str,  # noqa: F811
) -> None:
    (fixture_project / "ontheloop" / "project.yaml").write_text(
        project_text if "schema_version" in project_text else _SCHEMA_VERSION + project_text, encoding="utf-8"
    )
    with pytest.raises(SettingsError, match=needle):
        load(env={})


def test_load_fails_without_a_version_or_with_a_secret_in_the_clone(fixture_project: Path) -> None:  # noqa: F811
    (fixture_project / "ontheloop" / "project.yaml").write_text("clouds: {aws: {}}\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="missing 'schema_version'"):
        load(env={})
    _project(fixture_project, "")
    _clone(fixture_project, "ports: {change_surface: {github: {token: GITHUB_TOKEN}}}\n")
    with pytest.raises(SettingsError, match="ports.change_surface.github.token: a secret setting is never set"):
        load(env={})


@pytest.mark.parametrize("name", ["project.yaml", ".local/config.yaml"])
@pytest.mark.parametrize(
    ("body", "reason"),
    [(b"# caf\xe9\n", "cannot be read \\(UnicodeDecodeError\\)"), (b"project: {ref: 2026-13-45}\n", "cannot parse \\(line 1")],
)
def test_an_unusable_file_is_a_settings_error_that_names_it(
    fixture_project: Path,  # noqa: F811
    name: str,
    body: bytes,
    reason: str,
) -> None:
    target = fixture_project / "ontheloop" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)
    with pytest.raises(SettingsError, match=f"{target.name}: {reason}"):
        load(env={})


def test_a_file_the_system_will_not_open_is_a_settings_error(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = _live()

    def refuse(self: Path, *args: Any, **kwargs: Any) -> str:
        raise PermissionError(13, "denied", str(self))

    monkeypatch.setattr(Path, "read_text", refuse)
    with pytest.raises(SettingsError, match="project.yaml: cannot be read \\(PermissionError\\)"):
        load(env={}, schema=schema)


def test_env_snapshot_is_taken_at_load(fixture_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    schema = _fixture_schema(_row("fixture.setting", "string", "OTL_FIXTURE_SETTING", "built_in", "built_in"))
    monkeypatch.setenv("OTL_FIXTURE_SETTING", "at_load")
    settings = load(schema=schema)
    monkeypatch.setenv("OTL_FIXTURE_SETTING", "later")
    assert settings.get("fixture.setting").value == "at_load"
    assert load(schema=schema).get("fixture.setting").value == "later"


@pytest.mark.parametrize("applies_when", [{"region": "eu"}, {"port": "catalog"}, None])
def test_missing_with_an_unexpected_applies_when_raises_settings_error(
    fixture_project: Path,  # noqa: F811
    applies_when: Any,
) -> None:
    row = replace(_row("fixture.setting", "string", None, None, None), applies_when=applies_when)
    with pytest.raises(SettingsError, match="fixture.setting: no value; .* its registry row does not say when it is required"):
        load(env={}, schema=_fixture_schema(row)).get("fixture.setting")


def test_clone_file_unknown_key_warns(fixture_project: Path, caplog: pytest.LogCaptureFixture) -> None:  # noqa: F811
    _clone(fixture_project, "stray_key: 1\n")
    with caplog.at_level(logging.WARNING, logger="ontheloop.settings"):
        settings = load(env={})
    assert any("stray_key: unknown key" in r.getMessage() for r in caplog.records)
    assert settings.get("gates.plan_critic.verdict_source").value == _live_default("gates.plan_critic.verdict_source")


def test_get_refuses_secret_rootless_and_unknown_rows(fixture_project: Path) -> None:  # noqa: F811
    settings = load(env={})
    with pytest.raises(SettingsError, match="secrets port"):
        settings.get("ports.change_surface.github.token")
    with pytest.raises(SettingsError, match="path resolver"):
        settings.get("project.root")
    with pytest.raises(SettingsError, match="not a setting"):
        settings.get("no.such.key")


def test_explicit_project_root_and_injected_env(tmp_path: Path) -> None:
    root = make_fixture_project(tmp_path)
    settings = load(root, env={"OTL_PROJECT_ROOT": "/nonexistent"})
    assert settings.project_root == root.resolve()
    assert roots.resolve(root).project_root == root.resolve()


def test_package_imports_stdlib_yaml_and_paths_only(tmp_path: Path) -> None:
    allowed_third_party = {"yaml"}
    for path in sorted((REPO / "scripts" / "settings").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                if top == "scripts":
                    assert name.startswith("scripts.settings"), (path.name, name)
                elif top == "ontheloop":
                    assert name.startswith("ontheloop.paths"), (path.name, name)
                else:
                    assert top in sys.stdlib_module_names or top in allowed_third_party, (path.name, name)
    env = {"PYTHONPATH": f"{REPO}:{REPO / 'packages/ontheloop-py/src'}", "PATH": "/usr/bin:/bin"}
    result = subprocess.run(
        [sys.executable, "-c", "import scripts.settings"], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_region_read_from_settings_file(fixture_project: Path) -> None:  # noqa: F811
    from scripts.settings.read_setting import read_setting

    found = load(REPO, env={}).get("clouds.aws.region")
    assert found.layer == "project_file"
    assert re.fullmatch(r"[a-z]{2}(-gov)?-[a-z]+-[0-9]", found.value)
    assert found.value == read_setting((REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8"), "clouds.aws.region")
    _project(fixture_project, "clouds: {aws: {region: eu-west-2}}\n")
    _clone(fixture_project, "clouds: {aws: {region: us-east-1}}\n")
    with pytest.raises(SettingsError, match="exclude clone_file"):
        load(env={})
