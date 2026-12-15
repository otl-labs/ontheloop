"""_read_local_recs reads the retired recs cache under the project root (rec-5949)."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.sync.recommendations import _read_local_recs
from tests.fixtures.project_root import fixture_project  # noqa: F401


def test_absent_cache_reads_empty(fixture_project: Path) -> None:  # noqa: F811
    assert _read_local_recs() == []


def test_valid_and_malformed_lines(fixture_project: Path) -> None:  # noqa: F811
    cache = fixture_project / "logs" / ".recommendations-log.jsonl"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"id": "rec-1"}) + "\n\n# note\nnot json\n", encoding="utf-8")
    assert _read_local_recs() == [{"id": "rec-1"}]
