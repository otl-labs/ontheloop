"""Mirror tests for scripts/settings/read_setting.py (rec-5587): the stdlib reader of one scalar setting."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml

from scripts.settings import load
from scripts.settings import read_setting as module
from scripts.settings.read_setting import SettingReadError, main, read_setting

REPO = Path(__file__).resolve().parents[2]
_BLOCK = (
    "schema_version: 1\n"
    "# a comment\n"
    "ports:\n"
    "  scheduling:\n"
    "    adapter: eventbridge  # why\n"
    "  list:\n"
    "    - one\n"
    "    - two: 2\n"
    "\n"
    "clouds:\n"
    "  aws:  # the account\n"
    "    region: eu-west-2\n"
    "tail:\n"
    "- x\n"
)


def test_value_read_beside_comments_and_a_sequence() -> None:
    assert read_setting(_BLOCK, "clouds.aws.region") == "eu-west-2"
    assert read_setting(_BLOCK, "ports.scheduling.adapter") == "eventbridge"
    assert read_setting("---\na: b\n", "a") == "b"


def test_trailing_comments_after_an_intermediate_key_and_a_scalar_leaf() -> None:
    text = "clouds:  # note\n  aws:  # note\n    region: eu-west-2  # note\n"
    assert read_setting(text, "clouds.aws.region") == "eu-west-2"


@pytest.mark.parametrize(
    ("text", "key", "token"),
    [
        ("a: b\n", "a.b", "SETTING_MISSING"),
        ("a: b\n", "c", "SETTING_MISSING"),
        ("a:\n  - x\n", "a", "SETTING_UNREADABLE"),
        ("a:\n  b: c\n", "a", "SETTING_UNREADABLE"),
        ("a:\n\tb: c\n", "a.b", "SETTING_UNREADABLE"),
        ("a: 'b'\n", "a", "SETTING_UNREADABLE"),
        ('a: "b"\n', "a", "SETTING_UNREADABLE"),
        ("a: {b: c}\n", "a", "SETTING_UNREADABLE"),
        ("a: [b]\n", "a", "SETTING_UNREADABLE"),
        ("a: &x b\n", "a", "SETTING_UNREADABLE"),
        ("a: *x\n", "a", "SETTING_UNREADABLE"),
        ("a: !!str b\n", "a", "SETTING_UNREADABLE"),
        ("a: |\n  b\n", "a", "SETTING_UNREADABLE"),
        ("a: b\n---\nc: d\n", "a", "SETTING_UNREADABLE"),
        ("a: b\n...\n", "a", "SETTING_UNREADABLE"),
        ("--- x\na: b\n", "a", "SETTING_UNREADABLE"),
        ("a: b\na: c\n", "a", "SETTING_UNREADABLE"),
        ("a: b: c\n", "a", "SETTING_UNREADABLE"),
        ("a:\n  b: c\n    d: e\n", "a.b", "SETTING_UNREADABLE"),
        ("a:\n    b: c\n  d: e\n", "a.b", "SETTING_UNREADABLE"),
        ("a: b\n  c: d\n", "a", "SETTING_UNREADABLE"),
        ("- x\n", "a", "SETTING_UNREADABLE"),
        ("just text\n", "a", "SETTING_UNREADABLE"),
        ("a:\n", "a", "SETTING_UNREADABLE"),
        ("a: # c\n", "a", "SETTING_UNREADABLE"),
    ],
)
def test_rejected_forms_fail_closed(text: str, key: str, token: str) -> None:
    with pytest.raises(SettingReadError, match=token):
        read_setting(text, key)


@pytest.mark.parametrize("raw", ["true", "yes", "off", "~", "null", "123", "0x1f", "1.5", ".inf", "2026-12-17", "<<", "="])
def test_non_string_plain_scalars_are_refused_as_the_loader_reads_them(raw: str) -> None:
    if raw not in ("<<", "="):
        assert not isinstance(yaml.safe_load(f"a: {raw}\n")["a"], str)
    with pytest.raises(SettingReadError, match="SETTING_UNREADABLE"):
        read_setting(f"a: {raw}\n", "a")


@pytest.mark.parametrize("raw", ["eu-west-2", "v1.2.3", "1.2.3"])
def test_string_looking_values_print_and_equal_the_loader(raw: str) -> None:
    assert read_setting(f"a: {raw}\n", "a") == yaml.safe_load(f"a: {raw}\n")["a"]


def test_cli_prints_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(_BLOCK, encoding="utf-8")
    assert main([str(path), "clouds.aws.region"]) == 0
    assert capsys.readouterr().out == "eu-west-2\n"


def test_cli_exit_paths(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(_BLOCK, encoding="utf-8")
    assert main([str(path), "no.such"]) == 2
    assert "SETTING_MISSING no.such" in capsys.readouterr().err
    assert main([str(tmp_path / "absent.yaml"), "a"]) == 2
    assert "SETTING_UNREADABLE" in capsys.readouterr().err
    assert main([str(path)]) == 2
    assert "SETTING_UNREADABLE" in capsys.readouterr().err
    path.write_bytes(b"\xff\xfe")
    assert main([str(path), "a"]) == 2
    assert "SETTING_UNREADABLE" in capsys.readouterr().err
    path.write_text("a: 'q'\n", encoding="utf-8")
    assert main([str(path), "a"]) == 2
    assert "SETTING_UNREADABLE" in capsys.readouterr().err


def test_reader_and_loader_agree_on_the_tracked_file() -> None:
    text = (REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8")
    assert read_setting(text, "clouds.aws.region") == load(REPO, env={}).get("clouds.aws.region").value


def test_the_file_path_is_never_derived_from_the_module_location() -> None:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "__file__" not in names
    assert "pathlib" not in Path(module.__file__).read_text(encoding="utf-8")
