"""Tests for src/decision_id.py, the one spelling of a dec id in text (rec-6743)."""

from __future__ import annotations

import re

import pytest

from scripts.lambda_manifest import compute_affected_artifacts, load_all, stage_bundle
from src.decision_id import DEC_ID_TEXT


@pytest.mark.parametrize("text", ["dec-0", "dec-1", "dec-001", "dec-1000"])
def test_a_dec_id_in_any_width_matches(text: str) -> None:
    assert re.fullmatch(DEC_ID_TEXT, text)


@pytest.mark.parametrize("text", ["dec-", "dec-x", "dec:1", "otl-1", "Dec-1"])
def test_another_form_does_not_match(text: str) -> None:
    assert re.fullmatch(DEC_ID_TEXT, text) is None


def test_the_spelling_brings_no_group_of_its_own() -> None:
    assert re.compile(DEC_ID_TEXT).groups == 0


def test_no_lambda_zip_carries_the_spelling_or_the_write_models(tmp_path) -> None:
    assert compute_affected_artifacts(["src/decision_id.py", "src/schemas/decision.py", "src/schemas/__init__.py"]) == {}
    stage_bundle(load_all()["data-pipeline"], tmp_path, skip_pip=True)
    assert (tmp_path / "src/data/handlers/workflow_dispatcher_handler.py").is_file()
    assert not (tmp_path / "src/decision_id.py").exists() and not (tmp_path / "src/schemas").exists()
