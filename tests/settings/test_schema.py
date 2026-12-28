"""Mirror tests for scripts/settings/schema.py (rec-5581): findings name the key and never echo a value."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.paths.roots import CONTRACT_REL
from scripts.settings import SettingsError
from scripts.settings.schema import load_schema, parse_text, validate_document

REPO = Path(__file__).resolve().parents[2]
SCHEMA = load_schema(REPO)


def _check(text: str, role: str = "project_file") -> tuple[list[str], list[str]]:
    data, parse_findings = parse_text(text, "settings.yaml")
    if parse_findings:
        return parse_findings, []
    return validate_document(data, role, SCHEMA)  # type: ignore[arg-type]


def _v(body: str) -> str:
    return "schema_version: 1\n" + body


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ("bogus: 1\n", "bogus: unknown key"),
        (
            "ports: {catalog: {local_file: {path: x}}}\n",
            "ports.catalog.local_file.path: is a machine setting homed in clone_file",
        ),
        ("clouds: {aws: {region: 5}}\n", "clouds.aws.region: must be a string"),
        ("gates: {plan_critic: {advisory_runs: on}}\n", "gates.plan_critic.advisory_runs: must be one of"),
        ("on: 1\n", "a non-string key"),
        ("clouds: {aws: {region: [a]}}\n", "clouds.aws.region: must be a string"),
        ("clouds: {aws: {}, other: 1}\n", "clouds.other: unknown key"),
        ("project: {root: /x}\n", "project.root: has no file home"),
    ],
)
def test_tracked_file_rejects_unknown_misplaced_and_mistyped_keys(body: str, needle: str) -> None:
    findings, _ = _check(_v(body))
    assert any(needle in f for f in findings), findings


def test_secret_row_must_hold_a_variable_name_and_never_echoes_it() -> None:
    secret = "sk-live-abcdef"  # pragma: allowlist secret
    findings, _ = _check(_v(f"ports: {{run_persona: {{litellm: {{api_key: {{primary: {secret}}}}}}}}}\n"))
    assert findings and "must name the variable" in findings[0]
    assert secret not in " ".join(findings)
    ok, _ = _check(_v("ports: {run_persona: {litellm: {api_key: {primary: DEEPSEEK_API_KEY}}}}\n"))
    assert ok == []


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("project: {}\n", "missing 'schema_version' (add 'schema_version: 1' as the first line)"),
        ("schema_version: 2\n", "schema_version: is newer than this release supports; upgrade ontheloop"),
        ("schema_version: '1'\n", "schema_version: must be an integer"),
        ("schema_version: true\n", "schema_version: must be an integer"),
        ("schema_version: 0\n", "schema_version: is not a supported version"),
    ],
)
@pytest.mark.parametrize("role", ["project_file", "clone_file"])
def test_version_key_required_and_bounded(text: str, needle: str, role: str) -> None:
    findings, _ = _check(text, role)
    assert any(needle in f for f in findings), findings
    assert _check("schema_version: 1\n", role) == ([], [])


def test_duplicate_keys_rejected() -> None:
    findings, _ = _check("schema_version: 1\nclouds: {aws: {}}\nclouds: {aws: {}}\n")
    assert len(findings) == 1 and "duplicate key 'clouds'" in findings[0] and "line 3" in findings[0]
    merged, _ = _check("schema_version: 1\nbase: &b {x: 1}\nclouds:\n  <<: *b\n")
    assert len(merged) == 1 and "merge key" in merged[0]
    broken, _ = _check("schema_version: 1\nclouds: [unclosed\n")
    assert len(broken) == 1 and "cannot parse" in broken[0] and "unclosed" not in broken[0]


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        ("2026-13-45", "timestamp"),
        ("!!int s3cr3t", "int"),
        ("!!int ''", "int"),
        ("!!bool s3cr3t", "bool"),
        ("!!timestamp x", "timestamp"),
    ],
)
def test_a_value_that_cannot_be_built_is_one_finding(value: str, kind: str) -> None:
    data, findings = parse_text(f"schema_version: 1\nproject: {{ref: {value}}}\n", "settings.yaml")
    assert data is None
    assert findings == [f"settings.yaml: cannot parse (line 2, column 16): not a valid {kind} (quote the value if it is text)"]


def test_text_nested_past_the_recursion_limit_is_one_finding() -> None:
    deep = sys.getrecursionlimit()
    assert parse_text("[" * deep + "]" * deep, "settings.yaml") == (None, ["settings.yaml: cannot parse: nested too deeply"])


@pytest.mark.parametrize("body", [b"settings: 2026-13-45\n", b"# caf\xe9\n", b"settings: []\n"])
def test_an_unusable_registry_is_a_settings_error(tmp_path: Path, body: bytes) -> None:
    registry = tmp_path / CONTRACT_REL
    registry.parent.mkdir(parents=True)
    registry.write_bytes(body)
    with pytest.raises(SettingsError, match="cannot read the settings schema from .*project-configuration.yaml: [A-Za-z]+$"):
        load_schema(tmp_path)


@pytest.mark.parametrize("text", ["", "- a\n- b\n", "5\n"])
def test_non_mapping_top_level_is_one_finding(text: str) -> None:
    findings, _ = _check(text)
    assert findings == ["the top level must be a mapping"]


def test_port_template_matches_any_port_segment() -> None:
    assert _check(_v("ports: {verdict_plane: {adapter: github_actions}}\n")) == ([], [])
    assert _check(_v("ports: {foo: {adapter: x}}\n")) == ([], [])
    findings, _ = _check(_v("ports: {verdict_plane: {bogus: x}}\n"))
    assert any("ports.verdict_plane.bogus: unknown key" in f for f in findings)


def test_clone_file_unknown_keys_warn_and_misplaced_keys_fail() -> None:
    findings, warnings = _check(_v("stray: 1\nclouds: {aws: {profile: dev}}\n"), "clone_file")
    assert findings == [] and warnings == ["stray: unknown key"]
    findings, _ = _check(_v("gates: {plan_critic: {verdict_source: actions}}\n"), "clone_file")
    assert any("exclude clone_file" in f for f in findings)


def test_null_prefix_selects_nothing_and_says_how_to_fix() -> None:
    findings, _ = _check(_v("clouds:\n  aws:\n"))
    assert findings == ["clouds.aws: is empty and selects nothing; use `aws: {}`"]


def test_live_registry_types_every_file_home_row() -> None:
    missing: list[Any] = [r.id for r in SCHEMA.rows if r.kind in ("project", "machine") and r.file_homes and r.type is None]
    assert missing == []
