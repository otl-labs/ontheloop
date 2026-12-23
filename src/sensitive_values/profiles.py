"""Named profiles: ordered tuples of class ids, derived from each row's sensitivity in CLASSES order."""

from __future__ import annotations

from src.sensitive_values.classes import CLASSES

MARKER_FORMAT = "[REDACTED:{cls}]"

PROFILES: dict[str, tuple[str, ...]] = {
    "write_time": tuple(row.id for row in CLASSES.values() if row.sensitivity == "secret"),
    "read_masked": tuple(CLASSES),
}
