"""Class-row well-formedness."""

from __future__ import annotations

import re

import pytest

from scripts.checks.misc import sensitive_value_corpus as corpus
from src.sensitive_values import CLASSES, MARKER_FORMAT, PROFILES, DetectorClass, mask
from src.sensitive_values.engine import ACCEPT

_REQUIRED_CLASSES = {
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "ANTHROPIC_API_KEY",
    "GITHUB_TOKEN",
    "BEARER_TOKEN",
    "URL_CREDENTIAL",
    "PASSWORD_ASSIGNMENT",
    "X_AMZ_PARAM",
    "PRIVATE_KEY_BLOCK",
    "JSON_WEB_TOKEN",
    "PROVIDER_API_KEY",
    "VENDOR_TOKEN",
    "BASIC_CREDENTIAL",
    "KEYED_PASSWORD",
    "PASSWORD_FIELD",
    "KEYED_SECRET",
    "UNIQUE_ID",
    "ACCOUNT_ID",
    "ASSUMED_ROLE_SESSION",
    "SSO_HUB_PROFILE",
}


def test_rows_are_well_formed() -> None:
    assert _REQUIRED_CLASSES <= set(CLASSES)
    for class_id, row in CLASSES.items():
        assert row.id == class_id
        assert isinstance(row.regex, re.Pattern) and row.regex.pattern == row.pattern
        assert row.kind in {"whole", "keep_prefix"}
        if row.kind == "keep_prefix":
            assert row.regex.groups >= 1, class_id
        if row.accept is not None:
            assert row.accept.name in ACCEPT, class_id
            assert row.regex.groups >= 2, class_id


def test_ids_unique_and_in_no_profile_twice() -> None:
    for ids in PROFILES.values():
        assert len(ids) == len(set(ids))
        assert set(ids) <= set(CLASSES)


def test_replaced_part_refuses_a_marker() -> None:
    for class_id, row in CLASSES.items():
        marker = f"[REDACTED:{class_id}]"
        assert row.regex.search(marker) is None, class_id
        texts = (
            f"https://{marker}/x",
            f"password={marker}",
            f"assumed-role/R/{marker}",
            f"Bearer {marker}",
            f"--password {marker}",
            f'"password": "{marker}"',
            f"password: {marker}",
            f"api_key={marker}",
            f"Basic {marker}",
            f"sk-{marker}",
        )
        for text in texts:
            assert row.regex.search(text) is None, (class_id, text)


def test_every_class_row_declares_a_known_sensitivity() -> None:
    assert {row.sensitivity for row in CLASSES.values()} <= {"secret", "private"}
    with pytest.raises(TypeError):
        DetectorClass("X", "token", "x", "whole")  # type: ignore[call-arg]


def test_self_identifying_secret_shapes_are_masked() -> None:
    shapes = {"PRIVATE_KEY_BLOCK", "JSON_WEB_TOKEN", "PROVIDER_API_KEY", "VENDOR_TOKEN", "BASIC_CREDENTIAL"}
    cases = [case for case in corpus.positives() if case.class_id in shapes]
    assert {case.class_id for case in cases} == shapes
    for profile in ("write_time", "read_masked"):
        for case in cases:
            result = mask(case.text, profile)
            assert case.planted_value not in result.text, (profile, case.case_id)
            assert MARKER_FORMAT.format(cls=case.class_id) in result.text, (profile, case.case_id)
