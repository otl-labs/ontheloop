"""rec-8106: criteria that landed read met, and finished or overtaken items are closed."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from scripts.checks.hygiene import validate_placement, validate_prose_allowlist
from scripts.platform_roadmap_state import load

_REPO = Path(__file__).resolve().parents[2]
_ME = "roadmap-records-what-landed"
_A = "0eaa9fff387989247bdf57b16cefd9366c9293bc"  # pragma: allowlist secret -- git commit sha, not a credential
_B = "c20bfea4f945bbfe978e1f933b2bf236bd0174e7"  # pragma: allowlist secret -- git commit sha, not a credential
_C = "7b67e21d70f733f7137875195a16e71f59822a9c"  # pragma: allowlist secret -- git commit sha, not a credential
_RETIRED_CACHE = "recs-full-cache-retirement"

_MET = {
    "T1.10": {"c1": _A, "c2": _A, "c3": "closing-rule-shared-module", "c4": _A},
    "T1.17": {"c4": "t1-17-c4-supersession-guard-hardening"},
    "T2.19": {
        "c1": _B,
        "c2": _A,
        "c3": _B,
        "c4": _RETIRED_CACHE,
        "c5": _B,
        "c6": _A,
        "c7": _B,
        "c8": "t2-19-c10-recs-read-topology-guard",
        "c9": _RETIRED_CACHE,
        "c12": _B,
        "c13": _B,
        "c14": "ducklake-governed-deploy-channel",
    },
    "T4.18": {"c3": "delete-retired-executor", "c4": _C, "c6": "instruction-surface-boundary", "c7": _C},
    "T5.2": {"c1": _ME, "c2": _ME, "c3": _ME},
    "T5.5": {"c1": _C, "c2": _C, "c4": _ME, "c5": _ME},
}
_CLOSED = {
    "T1.10": "complete",
    "T1.17": "complete",
    "T3.10": "reserved",
    "T3.20": "complete",
    "T5.1": "reserved",
    "T5.2": "complete",
    "T5.5": "complete",
}


def _items() -> dict:
    return {item.id: item for item in load(_REPO / "docs/ROADMAP-PLATFORM.yaml").tier_items}


@pytest.mark.parametrize("item_id", sorted(_MET))
def test_landed_criteria_read_met(item_id: str) -> None:
    criteria = {c.id: c for c in _items()[item_id].exit_criteria}
    read = {cid: (criteria[cid].status, criteria[cid].met_by) for cid in _MET[item_id]}
    assert read == {cid: ("met", met_by) for cid, met_by in _MET[item_id].items()}


def test_finished_and_overtaken_items_are_closed() -> None:
    items = _items()
    assert {i: items[i].status for i in _CLOSED} == _CLOSED
    still_open = [(i, c.id) for i in _CLOSED for c in items[i].exit_criteria if c.status == "open"]
    assert still_open == []


def _intent_hits(root: Path, surfaces: list[str]) -> list[str]:
    """Tracked files that name INTENT- and a lower-case letter, including across a wrapped line or in UTF-16."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", *surfaces], cwd=root, capture_output=True, check=True).stdout
    hits = []
    for name in filter(None, listed.decode("utf-8").split("\0")):
        text = (root / name).read_bytes().replace(b"\0", b"").decode("utf-8", errors="replace")
        if any(m.group(1).islower() for m in re.finditer(r"INTENT-(?:\r?\n[ \t#*/]*)?(.)", text)):
            hits.append(name)
    return hits


def test_no_live_surface_cites_a_deleted_intent_document() -> None:
    surfaces = [".claude", ".github", "config", "docs/contracts", "ontheloop", "scripts", "src", "terraform"]
    assert _intent_hits(_REPO, surfaces) == []


def test_the_intent_search_reads_every_form_of_a_citation(tmp_path: Path) -> None:
    # Built from two halves so this file does not itself read as a citation.
    head = "docs/INTENT" + "-"
    cited = {
        "plain": f"see {head}foo.md".encode(),
        "accented": f"see {head}\u00e9tude.md".encode(),
        "wrapped": f"# see {head}\n# foo.md".encode(),
        "utf16": f"see {head}foo.md".encode("utf-16"),
    }
    passed = {"glob": f"no {head}*.md files".encode(), "other": b"PLAN-dcg-intent-capture"}
    for name, data in {**cited, **passed}.items():
        (tmp_path / name).write_bytes(data)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)

    assert _intent_hits(tmp_path, ["."]) == sorted(cited)


def test_a_new_intent_document_is_refused_by_both_general_checks() -> None:
    router = _REPO / "docs/contracts/file-router.yaml"
    new = "docs/INTENT-example.md"

    allowed, grandfathered, error = validate_placement._load_docs_root_allowlist(router)
    assert error is None and allowed is not None
    assert validate_placement._docs_root_stray_files({new}, allowed, grandfathered) == [new]

    allowed_globs, prose_grandfathered, fail_open, prose_error = validate_prose_allowlist._load_prose_allowlist(router)
    assert not fail_open and prose_error is None
    assert not validate_prose_allowlist.path_allowed(new, allowed_globs + prose_grandfathered)
