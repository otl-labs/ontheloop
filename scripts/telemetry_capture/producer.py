"""The one seam that names the schema file for the producer fingerprint (verify_due stays stdlib-only)."""

from __future__ import annotations

from scripts.telemetry_capture import verify_due


def fingerprint() -> str:
    """verify_due.producer_fingerprint over the field_semantics role, resolved against the root the code files hash from.

    A resolver error propagates: producer_changed is sticky, so hashing one as <absent> would skip compare for good.
    """
    from scripts.paths import resolve, role  # noqa: PLC0415

    return verify_due.producer_fingerprint(role("field_semantics", resolve(verify_due._repo_root())))
