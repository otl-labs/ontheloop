"""No terraform/personal function pins the ops-store schema path (rec-6152).

The loader (src/common/ducklake_scd2_schema.py) resolves the schema file beside itself in each zip, so the
environment setting would only repeat that default and block moving the file through the code channel.
"""

from __future__ import annotations

from tests.fixtures.terraform_hcl_blocks import _TERRAFORM_PERSONAL_DIR, tf_dir_file_texts

_SETTING = "DUCKLAKE_FIELD_SEMANTICS_PATH"


def assert_no_function_pins_the_schema_path(texts: dict[str, str]) -> None:
    assert texts, "no terraform files were scanned; the guard would pass on an empty tree"
    pinned = sorted(name for name, text in texts.items() if _SETTING in text)
    assert not pinned, f"{_SETTING} is set in {pinned}; the loader default resolves the schema path"


def test_no_terraform_function_pins_the_schema_path() -> None:
    assert_no_function_pins_the_schema_path(tf_dir_file_texts(_TERRAFORM_PERSONAL_DIR))


def test_schema_path_guard_rejects_a_pin() -> None:
    clean = {"a.tf": 'environment { variables = { OTHER = "x" } }'}
    assert_no_function_pins_the_schema_path(clean)
    pinned = {**clean, "b.tf": f'environment {{ variables = {{ {_SETTING} = "/var/task/x.yaml" }} }}'}
    try:
        assert_no_function_pins_the_schema_path(pinned)
    except AssertionError as err:
        assert "b.tf" in str(err)
    else:
        raise AssertionError("guard accepted a pinned file")


def test_schema_path_guard_rejects_an_empty_scan() -> None:
    try:
        assert_no_function_pins_the_schema_path({})
    except AssertionError as err:
        assert "scanned" in str(err)
    else:
        raise AssertionError("guard accepted an empty scan")
