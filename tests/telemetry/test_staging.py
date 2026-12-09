"""Mirror test for src/telemetry/staging.py (rec-6084; Decision 303 / 304)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.telemetry import staging
from src.telemetry.staging import (
    BODY_CAP_BYTES,
    format_status,
    parse_status,
    session_ref_pattern,
    staging_key,
    status_name,
)
from src.turn_capture import litellm_producer

ROOT = Path(__file__).resolve().parents[2]


def test_key_layout() -> None:
    assert staging_key("123", 2, "run-fallback", "code_reviewer") == (
        "transcript-staging/persona-verdict/v1/123/2/run-fallback/code_reviewer.json"
    )


@pytest.mark.parametrize(
    ("args", "field"),
    [
        (("", 1, "run", "r"), "run_id"),
        (("1a", 1, "run", "r"), "run_id"),
        (("1" * 21, 1, "run", "r"), "run_id"),
        (("1", 0, "run", "r"), "run_attempt"),
        (("1", True, "run", "r"), "run_attempt"),
        (("1", "1", "run", "r"), "run_attempt"),
        (("1", 1, "other", "r"), "job"),
        (("1", 1, "run", "a/b"), "route"),
        (("1", 1, "run", ""), "route"),
        ((1, 1, "run", "r"), "run_id"),
    ],
)
def test_key_refuses_bad_fields_naming_the_field(args: tuple, field: str) -> None:
    with pytest.raises(ValueError, match=field):
        staging_key(*args)


def test_session_ref_pattern_is_bound_to_the_run() -> None:
    pattern = session_ref_pattern("123", 1, "run")
    assert pattern.fullmatch("litellm:gha:123/1/run/0") and pattern.fullmatch("litellm:gha:123/1/run/42")
    for bad in (
        "litellm:gha:124/1/run/0",
        "litellm:gha:123/2/run/0",
        "litellm:gha:123/1/run-fallback/0",
        "litellm:gha:123/1/run/",
    ):
        assert pattern.fullmatch(bad) is None
    with pytest.raises(ValueError):
        session_ref_pattern("x", 1, "run")


def test_status_round_trip_and_grammar() -> None:
    assert status_name("code_reviewer") == "transcript-code_reviewer.status"
    with pytest.raises(ValueError):
        status_name("a b")
    for cls in staging.SKIPPED_CLASSES:
        assert parse_status(format_status("skipped", cls)) == ("skipped", cls)
    for cls in staging.FAILED_CLASSES:
        assert parse_status(format_status("failed", cls) + "\n") == ("failed", cls)
    assert format_status("staged") == "staged" and parse_status("staged") == ("staged", None)
    for bad in ("", "staged now", "skipped", "skipped bogus", "failed no_events", "STAGED", None):
        assert parse_status(bad).kind == "unreadable"  # type: ignore[arg-type]
    for args in (("staged", "x"), ("skipped", None), ("bogus", None)):
        with pytest.raises(ValueError):
            format_status(*args)


def test_body_cap_is_48_mib() -> None:
    assert BODY_CAP_BYTES == 48 * 1024 * 1024


def test_producer_constant_matches_the_litellm_producer() -> None:
    assert staging.LITELLM_PRODUCER == litellm_producer.PRODUCER


def test_staging_names_match_the_terraform_locals() -> None:
    tf = (ROOT / "terraform/personal/ducklake_lambdas.tf").read_text(encoding="utf-8")
    assert f'transcript_staging_data_prefix            = "{staging.STAGING_ROOT}"' in tf
    assert (
        'transcript_staging_persona_verdict_prefix = "${local.transcript_staging_data_prefix}/'
        f'{staging.PERSONA_VERDICT_SURFACE}"' in tf
    )
