"""Blindness screen and operator sample over a disposition pass directory (rec-5994)."""

from __future__ import annotations

import json
import math
import random
import re
from pathlib import Path
from typing import Any

from scripts.personas.disposition.packets import lookup_prefix, token
from scripts.personas.findings_record import REDACTED, SAFE

LANE_WORDS = re.compile(
    r"\b(actions|in_session|in-session|deepseek|claude|opus|sonnet|haiku|fable|served_model|lane)\b", re.IGNORECASE
)
ID_LIKE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*[0-9][A-Za-z0-9_-]*")
CRITIQUE_ID = re.compile(r"[A-Z]{2,6}[0-9]{1,2}-[0-9]{2}")
FIXED_TOKENS = ("litellm:", "toolu_", "actions_only_high", "divergent_high", "under_graded", REDACTED, "[REDACTED:")
CARD_OWN_FIELDS = ("gloss", "for", "against", "area", "impact")
AREAS = ("cost", "taste", "risk")


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _ids(directory: Path) -> set[str]:
    out: set[str] = set()
    for path in directory.glob("key-*.json"):
        for box in _json(path)["inputs"].values():
            for c in box["claims"].values():
                for ref in c["refs"]:
                    if ref[1]:
                        out.add(str(ref[1]))
                        prefix = lookup_prefix(str(ref[1])) if c.get("lane") != "actions" else None
                        if prefix and ID_LIKE.fullmatch(prefix):
                            out.add(prefix)
    return out


def _token_hits(text: str, ids: set[str]) -> list[str]:
    hits = [t for t in FIXED_TOKENS if t in text]
    hits += ["finding_id" for i in sorted(ids) if token(i).search(text)]
    hits += ["critique_id"] if CRITIQUE_ID.search(text) else []
    return hits


def tells(directory: Path) -> list[str]:
    """Lane tells: lane words in packets and the card writer's own fields, lane-identifying tokens in every field."""
    ids, hits = _ids(directory), []
    for path in sorted((directory / "packets").glob("*/*.json")):
        text = path.read_text(encoding="utf-8")
        rel = f"packets/{path.parent.name}/{path.name}"
        doc = _json(path)
        prose = json.dumps({k: v for k, v in doc.items() if k != "claims"}) + "\n".join(c["title"] for c in doc["claims"])
        # an anchor is a verbatim repository path both lanes cite alike (a .claude/ path is no lane tell): tokens only
        hits += [f"{rel} lane_word" for _ in LANE_WORDS.findall(prose)]
        hits += [f"{rel} {t}" for t in _token_hits(text, ids)]
        hits += [f"{rel} unsafe_anchor" for c in doc["claims"] if not SAFE.fullmatch(str(c["anchor"]))]
    for path in sorted((directory / "cards").glob("*/*.json")):
        rel = f"cards/{path.parent.name}/{path.name}"
        for card in _json(path)["cards"]:
            for name, value in card.items():
                text = "\n".join(_strings(value))
                if name in CARD_OWN_FIELDS:
                    hits += [f"{rel} {card['claim_id']}.{name} lane_word" for _ in LANE_WORDS.findall(text)]
                hits += [f"{rel} {card['claim_id']}.{name} {t}" for t in _token_hits(text, ids)]
    return hits


def _pool(directory: Path) -> list[dict[str, Any]]:
    pool: list[dict[str, Any]] = []
    for path in sorted(directory.glob("key-*.json")):
        key = _json(path)
        persona = key["persona"]
        breaks = {(it["input"], c) for it in key["items"] if it["kind"] == "break" for c in it["decisive"]}
        for card_file in sorted((directory / "cards" / persona).glob("*.json")):
            doc = _json(card_file)
            for card in doc["cards"]:
                pool.append(
                    {
                        "persona": persona,
                        "input": doc["input"],
                        "claim_id": card["claim_id"],
                        "area": card.get("area"),
                        "decisive_break": (doc["input"], card["claim_id"]) in breaks,
                    }
                )
    return pool


def sample(directory: Path, n: int = 20, seed: str = "0") -> list[dict[str, str]]:
    """n claims for the operator: a code_reviewer floor, at least half cost/taste/risk, break claims, then the rest."""
    rng = random.Random(seed)
    pool = _pool(directory)
    rng.shuffle(pool)
    chosen: list[dict[str, Any]] = []

    def take(rows: list[dict[str, Any]], limit: int) -> None:
        for row in rows:
            if len(chosen) >= n or limit <= 0:
                return
            if row not in chosen:
                chosen.append(row)
                limit -= 1

    take([r for r in pool if r["persona"] == "code_reviewer"], 3)
    have = sum(r["area"] in AREAS for r in chosen)
    take([r for r in pool if r["area"] in AREAS], max(0, math.ceil(n / 2) - have))
    take([r for r in pool if r["decisive_break"]], n)
    take(pool, n)
    rng.shuffle(chosen)
    out = [{k: r[k] for k in ("persona", "input", "claim_id")} for r in chosen]
    (directory / "sample.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def sample_decisive(directory: Path, n: int = 20, seed: str = "0") -> list[dict[str, str]]:
    """n decisive claims of the key, both personas, seeded; written to repeat-sample.json for the report-only repeat."""
    pool: list[dict[str, str]] = []
    for path in sorted(directory.glob("key-*.json")):
        key = _json(path)
        for it in key["items"]:
            if it.get("status") != "judge":
                continue
            for cid in it["decisive"]:
                entry = {"persona": key["persona"], "input": it["input"], "claim_id": cid}
                if entry not in pool:
                    pool.append(entry)
    random.Random(f"{seed}:decisive").shuffle(pool)
    out = pool[:n]
    (directory / "repeat-sample.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
