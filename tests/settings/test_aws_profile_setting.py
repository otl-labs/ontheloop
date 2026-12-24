"""The AWS profile name is a project setting (rec-6317 chain): value, precedence, row shape and the read copy."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.aws_profile import DEFAULT_SSO_PROFILE
from scripts.settings import load
from scripts.settings.schema import load_schema
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
KEY = "clouds.aws.profile"


def _project_data() -> dict:
    return yaml.safe_load((REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_project_file_holds_the_profile_name(fixture_project: Path) -> None:  # noqa: F811
    _write(fixture_project / "ontheloop" / "project.yaml", (REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8"))
    got = load(env={}, schema=load_schema(REPO)).get(KEY)
    assert isinstance(got.value, str) and got.value
    assert got.layer == "project_file"
    assert got.value == _project_data()["clouds"]["aws"]["profile"]


def test_clone_file_and_override_variable_beat_the_project_file(fixture_project: Path) -> None:  # noqa: F811
    schema = load_schema(REPO)
    _write(fixture_project / "ontheloop" / "project.yaml", "schema_version: 1\nclouds: {aws: {profile: from_project}}\n")
    _write(
        fixture_project / "ontheloop" / ".local" / "config.yaml", "schema_version: 1\nclouds: {aws: {profile: from_clone}}\n"
    )
    got = load(env={}, schema=schema).get(KEY)
    assert (got.value, got.layer) == ("from_clone", "clone_file")
    got = load(env={"OTL_AWS_PROFILE": "from_env"}, schema=schema).get(KEY)
    assert (got.value, got.layer) == ("from_env", "override_variable")


def test_profile_row_is_a_project_setting() -> None:
    row = load_schema(REPO).row_for_key(KEY)
    assert row is not None
    assert (row.kind, row.variable, row.homes["local"]) == ("project", "OTL_AWS_PROFILE", ("project_file",))
    contract = yaml.safe_load((REPO / "docs" / "contracts" / "project-configuration.yaml").read_text(encoding="utf-8"))
    raw = next(r for r in contract["settings"] if r["id"] == KEY)
    assert raw["exports"] == ["AWS_PROFILE"]


def test_resolver_constant_equals_the_setting() -> None:
    assert DEFAULT_SSO_PROFILE == load(REPO, env={}, schema=load_schema(REPO)).get(KEY).value
