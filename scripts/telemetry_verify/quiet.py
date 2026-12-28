"""Silence logging for one call and then put the caller's level back (rec-6491)."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator


@contextlib.contextmanager
def logging_silenced() -> Iterator[None]:
    """logging.disable is process-wide: a main() that never restored it silenced every later caller in the same process."""
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)
