"""Tests for src/common/ducklake_version -- 100% coverage of the SSOT loader."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

import src.common.ducklake_version as dv  # noqa: E402

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_version_yaml(tmp_path: Path, content: str) -> Path:
    p = tmp_path / "version.yaml"
    p.write_text(content, encoding="utf-8")
    return p


def _clear_cache():
    dv._load_version_config_cached.cache_clear()


# ---------------------------------------------------------------------------
# pinned_duckdb_version -- reads the real config
# ---------------------------------------------------------------------------


def test_pinned_duckdb_version_reads_real_config():
    _clear_cache()
    pin = dv.pinned_duckdb_version()
    raw = yaml.safe_load(dv._version_config_path().read_text(encoding="utf-8"))
    assert pin == raw["duckdb_version"] and pin in raw["verified_engine_versions"] and re.fullmatch(r"\d+\.\d+\.\d+", pin)


def test_ducklake_format_reads_real_config():
    _clear_cache()
    fmt = dv.ducklake_format()
    assert fmt == "v1.0"


def test_extension_platform_reads_real_config():
    _clear_cache()
    plat = dv.extension_platform()
    assert plat == "linux_amd64"


# ---------------------------------------------------------------------------
# env override -- DUCKLAKE_VERSION_CONFIG
# ---------------------------------------------------------------------------


def test_env_override_flows_through_pinned_duckdb_version(tmp_path, monkeypatch):
    p = _write_version_yaml(
        tmp_path,
        'duckdb_version: "9.9.9"\nducklake_format: "v2.0"\nextension_platform: "arm64"\n',
    )
    _clear_cache()
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    assert dv.pinned_duckdb_version() == "9.9.9"
    assert dv.ducklake_format() == "v2.0"
    assert dv.extension_platform() == "arm64"
    _clear_cache()


def test_env_override_absent_uses_default(monkeypatch):
    monkeypatch.delenv(dv._VERSION_CONFIG_ENV, raising=False)
    _clear_cache()
    assert dv._version_config_path() == dv._DEFAULT_VERSION_CONFIG_PATH


# ---------------------------------------------------------------------------
# cascade assertion -- sentinel version flows through
# ---------------------------------------------------------------------------


def test_cascade_sentinel_version(tmp_path, monkeypatch):
    """Overriding the one SSOT value must flow through pinned_duckdb_version()."""
    p = _write_version_yaml(
        tmp_path,
        'duckdb_version: "7.7.7"\nducklake_format: "v1.0"\nextension_platform: "linux_amd64"\n',
    )
    _clear_cache()
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    assert dv.pinned_duckdb_version() == "7.7.7"
    _clear_cache()


# ---------------------------------------------------------------------------
# caching
# ---------------------------------------------------------------------------


def test_repeated_calls_are_cached(tmp_path, monkeypatch):
    p = _write_version_yaml(
        tmp_path,
        'duckdb_version: "1.2.3"\nducklake_format: "v1.0"\nextension_platform: "linux_amd64"\n',
    )
    _clear_cache()
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    first = dv.pinned_duckdb_version()
    p.write_text('duckdb_version: "9.9.9"\n', encoding="utf-8")  # mutate -- should not be seen
    second = dv.pinned_duckdb_version()
    assert first == second == "1.2.3"  # cached value returned
    _clear_cache()


# ---------------------------------------------------------------------------
# fail-loud on bad config (explicit call only, never at import)
# ---------------------------------------------------------------------------


def test_missing_file_raises_on_explicit_call(tmp_path, monkeypatch):
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(tmp_path / "no_such.yaml"))
    _clear_cache()
    with pytest.raises(FileNotFoundError):
        dv.pinned_duckdb_version()
    _clear_cache()


def test_empty_file_raises_on_explicit_call(tmp_path, monkeypatch):
    p = tmp_path / "empty.yaml"
    p.write_text("", encoding="utf-8")
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    _clear_cache()
    with pytest.raises((ValueError, yaml.YAMLError)):
        dv.pinned_duckdb_version()
    _clear_cache()


def test_malformed_yaml_raises_on_explicit_call(tmp_path, monkeypatch):
    p = tmp_path / "bad.yaml"
    p.write_text("not: valid: yaml:\n  - [broken", encoding="utf-8")
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    _clear_cache()
    with pytest.raises((ValueError, yaml.YAMLError)):
        dv.pinned_duckdb_version()
    _clear_cache()


def test_missing_duckdb_version_key_raises(tmp_path, monkeypatch):
    p = _write_version_yaml(tmp_path, 'ducklake_format: "v1.0"\n')
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    _clear_cache()
    with pytest.raises(ValueError, match="duckdb_version"):
        dv.pinned_duckdb_version()
    _clear_cache()


def test_non_mapping_yaml_raises(tmp_path, monkeypatch):
    p = tmp_path / "list.yaml"
    p.write_text("- a\n- b\n", encoding="utf-8")
    monkeypatch.setenv(dv._VERSION_CONFIG_ENV, str(p))
    _clear_cache()
    with pytest.raises(ValueError, match="mapping"):
        dv.pinned_duckdb_version()
    _clear_cache()


# ---------------------------------------------------------------------------
# no-import-raise invariant (AGENTS.md)
# ---------------------------------------------------------------------------


def test_module_imports_without_error():
    """Importing the module must never raise -- pure defs only."""
    import importlib  # noqa: PLC0415

    importlib.reload(dv)


# ---------------------------------------------------------------------------
# attach_format_option -- holds a catalog at the declared format on a 2.x engine only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("engine", "option"), [("1.5.4", ""), ("2.0.1", ", DUCKLAKE_VERSION '1.0'"), ("2.1.0", ", DUCKLAKE_VERSION '1.0'")]
)
def test_attach_format_option_follows_the_engine_line(engine, option):
    _clear_cache()
    assert dv.attach_format_option(engine) == option


# ---------------------------------------------------------------------------
# expected_engine_version -- the function's own setting, limited to rehearsed engines
# ---------------------------------------------------------------------------


@pytest.fixture
def _two_engines(tmp_path, monkeypatch):
    p = _write_version_yaml(tmp_path, 'duckdb_version: "1.5.4"\nverified_engine_versions: ["1.5.4", "2.0.1"]\n')
    _clear_cache()
    monkeypatch.setenv("DUCKLAKE_VERSION_CONFIG", str(p))
    monkeypatch.delenv("DUCKLAKE_ENGINE_VERSION", raising=False)
    yield
    _clear_cache()


def test_expected_engine_is_the_pin_when_the_function_states_none(_two_engines):
    assert dv.expected_engine_version() == "1.5.4"


def test_expected_engine_is_the_functions_own_setting(_two_engines, monkeypatch):
    monkeypatch.setenv("DUCKLAKE_ENGINE_VERSION", "2.0.1")
    assert dv.expected_engine_version() == "2.0.1"


@pytest.mark.parametrize("stated", ["", "2.0.0", "2"])
def test_expected_engine_refuses_an_unrehearsed_or_empty_setting(_two_engines, monkeypatch, stated):
    monkeypatch.setenv("DUCKLAKE_ENGINE_VERSION", stated)
    with pytest.raises(ValueError, match="verified_engine_versions"):
        dv.expected_engine_version()


@pytest.mark.parametrize("declared", ["", 'verified_engine_versions: "1.5.4"\n'])
def test_expected_engine_refuses_every_setting_without_a_declared_list(tmp_path, monkeypatch, declared):
    p = _write_version_yaml(tmp_path, f'duckdb_version: "1.5.4"\n{declared}')
    _clear_cache()
    monkeypatch.setenv("DUCKLAKE_ENGINE_VERSION", "1.5.4")
    with pytest.raises(ValueError, match="verified_engine_versions"):
        dv.expected_engine_version(p)


def test_ssot_header_names_only_importable_modules_and_every_step():
    header = dv._DEFAULT_VERSION_CONFIG_PATH.read_text(encoding="utf-8").split("duckdb_version:", 1)[0]
    modules = re.findall(r"-m (scripts[\w.]+)", header)
    assert modules and all(importlib.util.find_spec(m) is not None for m in modules)
    assert "requirements.in" in header and "pip-compile" in header
