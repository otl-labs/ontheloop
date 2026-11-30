"""The release namespace Decision (rec-5565, audit RB-16): entry clauses and the roadmap's decided build root.

N is resolved from docs/decisions-index.json by the entry's title, never hard-coded.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tests.fixtures.decision_entry import decision_entry

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_TITLE = "A release is one ontheloop Python distribution built from packages/ontheloop-py/"
_PACKAGE = "packages/ontheloop-py/src/ontheloop/"


def _decision_number() -> int:
    rows = json.loads((_REPO / "docs/decisions-index.json").read_text(encoding="utf-8"))["decisions"]
    hits = [r["number"] for r in rows if (r.get("title") or "").startswith(_TITLE)]
    assert len(hits) == 1, hits
    return hits[0]


def _envelope(entry: str) -> dict:
    return yaml.safe_load(re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL).group(1))


def test_decision_names_namespace_and_build_root() -> None:
    text = (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")
    entry = decision_entry(text, _decision_number())
    assert _envelope(entry)["kind"]["value"] == "direction"
    decision = " ".join(entry.split("**Decision:**", 1)[1].split("**Options considered:**", 1)[0].split())
    assert re.findall(r"(?:^|\s)(\d)\. \*\*", decision) == [str(i) for i in range(1, 8)]
    for phrase in (
        "A release is the `ontheloop` distribution, a wheel and an sdist published to PyPI",
        "one regular top-level package, `ontheloop`, and the `otl` command",
        "No release ships a top-level `scripts` or `src` package",
        "packages/ontheloop-py/ is the single build root, in src layout (packages/ontheloop-py/src/ontheloop/)",
        "no root src/ontheloop/ is created",
        "`aws` and `github` first; the core installs without them",
        "one package per change, lowest dependency layer first",
        "moves onto the path resolver (rec-5564) in an earlier change than its move",
        "`ontheloop` never imports `scripts` or `src`",
        "never a Python module or `__init__.py`",
    ):
        assert phrase in decision, phrase


def test_roadmap_names_the_decided_build_root() -> None:
    items = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))["tier_items"]
    t424 = next(i for i in items if i["id"] == "T4.24")
    assert {"packages/ontheloop-py/pyproject.toml", _PACKAGE} <= set(t424["files_in_scope"])
    stale = [(i["id"], f) for i in items for f in i.get("files_in_scope") or [] if str(f).startswith("src/ontheloop")]
    assert stale == []
