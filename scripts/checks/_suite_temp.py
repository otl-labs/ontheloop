"""A temporary root of its own for the big test run, so that no later check has to delete its files.

pytest keeps the last three temporary folders under its root, and the next run to finish there deletes the older ones. Under
the shared root that is the next check that starts a small pytest run: on a hosted runner it spent 63 s deleting the suite's
files. Here only a later big run clears them, by the same rule.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

_ENV = "PYTEST_DEBUG_TEMPROOT"


@contextlib.contextmanager
def suite_temp_root() -> Iterator[None]:
    """Name this user's suite root in the environment for the block; a root that the caller already set is kept."""
    if os.environ.get(_ENV):
        yield
        return
    user = os.getuid() if hasattr(os, "getuid") else "user"
    root = Path(tempfile.gettempdir()) / f"ontheloop-suite-{user}"
    root.mkdir(mode=0o700, exist_ok=True)
    os.environ[_ENV] = str(root)
    try:
        yield
    finally:
        os.environ.pop(_ENV, None)
# timing trial, never merged
