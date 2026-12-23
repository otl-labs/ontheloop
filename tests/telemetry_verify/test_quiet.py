"""logging_silenced: nothing is logged inside, and the level the caller had is back afterwards."""

from __future__ import annotations

import logging

import pytest

from scripts.telemetry_verify.quiet import logging_silenced


@pytest.mark.parametrize("before", [logging.NOTSET, logging.WARNING])
def test_the_callers_level_is_back_after_a_return_and_after_an_exception(before: int) -> None:
    original = logging.root.manager.disable
    logging.disable(before)
    try:
        with logging_silenced():
            assert not logging.getLogger("quiet").isEnabledFor(logging.CRITICAL)
        assert logging.root.manager.disable == before
        with pytest.raises(ValueError), logging_silenced():
            raise ValueError
        assert logging.root.manager.disable == before
    finally:
        logging.disable(original)
