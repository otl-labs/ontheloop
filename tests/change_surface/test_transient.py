"""scripts/change_surface/transient.py: the transient status registry accessor (rec-6239)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.change_surface import transient
from scripts.paths import role


def test_shipped_file_shape() -> None:
    statuses = transient._load(role("transient_statuses"), "github")
    assert statuses and all(type(s) is int and 400 <= s <= 599 for s in statuses)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "gitlab: {transient_statuses: [502]}\n",
        "github: {description: x}\n",
        "github: {transient_statuses: []}\n",
        "github: {transient_statuses: ['502']}\n",
        "github: {transient_statuses: [399]}\n",
        "github: {transient_statuses: [600]}\n",
        "github: {transient_statuses: [true]}\n",
        "[1, 2]\n",
        "github: [\n",
    ],
)
def test_malformed_file_raises(tmp_path: Path, text: str | None) -> None:
    path = tmp_path / "transient_statuses.yaml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="transient_statuses.yaml"):
        transient._load(path, "github")


def test_accessor_reads_the_role() -> None:
    transient.transient_statuses.cache_clear()
    assert transient.transient_statuses("github") == transient._load(role("transient_statuses"), "github")
