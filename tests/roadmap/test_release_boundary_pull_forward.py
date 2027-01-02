"""rec-5562: the release-boundary pull-forward is a live roadmap item; T4.24 keeps the deferred remainder."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
_ITEM = "T4.40"
_PULLED = ("now", "after_prerequisite", "after_sit_prod")
_SLICE_RECS = {
    "NEW-2": "rec-5563",
    "NEW-3": "rec-5564",
    "T4.24:c5": "rec-5565",
    "T4.24:c7": "rec-5566",
    "T4.24:c3": "rec-5567",
    "NEW-4": "rec-5568",
    "NEW-12": "rec-5569",
    "NEW-14": "rec-5570",
    "NEW-27": "rec-5572",
    "NEW-5": "rec-5573",
    "NEW-6": "rec-5574",
    "NEW-7": "rec-5575",
    "NEW-8": "rec-5576",
    "NEW-9": "rec-5577",
    "NEW-10": "rec-5578",
    "T4.24:c12": "rec-5579",
    "NEW-16": "rec-5580",
    "T4.24:c14": "rec-5581",
    "T4.24:c17": "rec-5582",
    "NEW-17": "rec-5583",
    "NEW-11": "rec-5584",
    "NEW-13": "rec-5585",
    "NEW-15": "rec-5586",
    "T4.24:c16": "rec-5587",
    "T4.24:c9": "rec-5588",
    "NEW-18": "rec-5589",
    "NEW-25": "rec-5590",
    "NEW-19": "rec-5591",
    "NEW-20": "rec-5592",
    "T4.24:c1": "rec-5593",
    "NEW-21": "rec-5594",
    "NEW-22": "rec-5849",
}
_Q10_RECS = ("rec-5571", "rec-5595")
_REHOMED = ("c1", "c5", "c16")
_MET = {
    "rec-5274": "structural-assumptions-split",
    "rec-5563": "release-classification-table",
    "rec-5565": "release-namespace-decision",
    "rec-5566": "decision-id-prefixes",
    "rec-5567": "released-version-rule-per-plane",
    "rec-5568": "sloc-decompose-first-text",
    "rec-5569": "persona-guidance-slots",
    "rec-5570": "instruction-surface-boundary",
    "rec-5571": "vendor-sdk-import-freeze",
    "rec-5573": "unmediated-repo-paths",
    "rec-5575": "small-check-domains-onto-resolver",
    "rec-5576": "hooks-read-project-dir",
    "rec-6119": "t440-relief-valve-and-copied-lists-met",
}


def _items() -> dict[str, dict]:
    doc = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))
    return {i["id"]: i for i in doc["tier_items"]}


def _criteria(item: dict) -> dict[str, dict]:
    return {c["id"]: c for c in item["exit_criteria"]}


def _citing(item: dict, rec: str) -> list[dict]:
    return [c for c in item["exit_criteria"] if re.search(rf"\b{rec}\b", c["text"])]


def test_pull_forward_item_is_live_and_t4_24_depends_on_it() -> None:
    items = _items()
    live, t424 = items[_ITEM], items["T4.24"]
    assert live["status"] in {"not_started", "in_progress"}, live["status"]
    assert not [d for d in live.get("depends_on") or [] if items[d]["status"] == "deferred_post_mvp"]
    assert t424["status"] == "deferred_post_mvp" and _ITEM in t424["depends_on"], t424["depends_on"]
    crit = _criteria(t424)
    assert all(crit[k]["status"] == "rehomed" and crit[k]["met_by"] == _ITEM for k in _REHOMED), crit
    kept = [k for k, c in crit.items() if c["status"] == "open"]
    assert {"c2", "c3", "c4", "c6", "c7", "c8", "c9", "c10", "c11", "c12", "c13", "c14", "c15"} <= set(kept), kept
    remainder = " ".join(crit[k]["text"] for k in kept)
    for phrase in ("per-file decision split", "stable interface", "ops_decisions"):
        assert phrase in remainder, phrase


def test_every_pulled_forward_slice_maps_to_one_live_criterion() -> None:
    audit = yaml.safe_load((_REPO / "audits/release-boundary-79f93f087.yaml").read_text(encoding="utf-8"))
    slices = audit["audit"]["pull_forward_sequencing"]
    pulled = {k for k, v in slices.items() if v["verdict"] in _PULLED and k != "NEW-1"}
    recs = {_SLICE_RECS.get(k, k) for k in pulled} | set(_Q10_RECS)
    assert all(r.startswith("rec-") for r in recs), sorted(recs)
    live = _items()[_ITEM]
    unmapped = sorted(r for r in recs if len(_citing(live, r)) != 1)
    assert unmapped == [], unmapped


def test_closed_slices_are_recorded_met() -> None:
    live = _items()[_ITEM]
    for rec, slug in _MET.items():
        (crit,) = _citing(live, rec)
        assert crit["status"] == "met" and crit["met_by"] == slug, (rec, crit)


def test_c5_names_the_pin_as_decision_301_amended_it() -> None:
    (crit,) = _citing(_items()[_ITEM], "rec-5567")
    text = crit["text"]
    for phrase in ("Decision 296", "Decision 185 clause 3", "Decision 301 clause 7", "Decision 196 clause 8"):
        assert phrase in text, phrase
    assert "pin file" not in text, text


def test_c7_and_c51_say_what_was_built() -> None:
    live = _items()[_ITEM]
    (c7,) = _citing(live, "rec-5274")
    for phrase in ("docs/contracts/structural-assumptions.yaml", "per-row byte limit"):
        assert phrase in c7["text"], phrase
    (c51,) = _citing(live, "rec-6119")
    for phrase in (
        ".python-version",
        "held equal to their contracts",
        "deploy_targets.prod_functions",
        "the prod Terraform must declare",
    ):
        assert phrase in c51["text"], phrase
    for phrase in ("come from one list", "Lists copied into code and workflows read"):
        assert phrase not in c51["text"], phrase


def test_cloud_binding_waits_on_the_promotion_train_and_executor() -> None:
    (crit,) = _citing(_items()[_ITEM], "rec-5849")
    assert crit["status"] == "open"
    assert {(b["ref"], b["until"]) for b in crit["blocked_by"]} >= {("T2.58", "complete"), ("T4.1", "complete")}
