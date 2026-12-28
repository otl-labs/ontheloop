"""Profile membership and the pinned fingerprints (a class-row or profile change is a reviewed edit here)."""

from __future__ import annotations

from src.sensitive_values import CLASSES, MARKER_FORMAT, PROFILES, fingerprint

PRE_CHANGE_CLASS_ORDER = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "ANTHROPIC_API_KEY",
    "GITHUB_TOKEN",
    "BEARER_TOKEN",
)
ADDED = (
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
)
PINNED_FINGERPRINTS = {
    "write_time": "write_time@3ad860f5a503f902",
    "read_masked": "read_masked@8ad665e710d6f4f3",
}


def test_write_time_profile_holds_every_secret_class() -> None:
    ids = PROFILES["write_time"]
    assert ids == tuple(row.id for row in CLASSES.values() if row.sensitivity == "secret")
    assert {"URL_CREDENTIAL", "PASSWORD_ASSIGNMENT", "X_AMZ_PARAM", *PRE_CHANGE_CLASS_ORDER} <= set(ids)


def test_write_time_members_are_pinned() -> None:
    assert PROFILES["write_time"] == PRE_CHANGE_CLASS_ORDER + ADDED[:11]


def test_read_masked_is_write_time_then_added() -> None:
    assert PROFILES["read_masked"] == PRE_CHANGE_CLASS_ORDER + ADDED
    assert all(class_id in CLASSES for ids in PROFILES.values() for class_id in ids)


def test_marker_format() -> None:
    assert MARKER_FORMAT.format(cls="ACCOUNT_ID") == "[REDACTED:ACCOUNT_ID]"


def test_profile_fingerprints_pinned() -> None:
    assert {name: fingerprint(name) for name in PROFILES} == PINNED_FINGERPRINTS
