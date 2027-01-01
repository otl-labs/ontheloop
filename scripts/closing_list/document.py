"""One closing list: its rules, shape and which recs may stand on it. The verdict jobs load this, so it imports only yaml."""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from typing import Any

import yaml

from scripts.paths import contract_schema

CONTRACT = "recommendation-relevance.yaml"
REC_RE = re.compile(r"^rec-\d+$")
STORED = ("priority", "title", "file", "context", "acceptance")
OTHER = ("id", "status", "priority", "title", "context", "acceptance")
NEEDS_OTHER = ("replaced", "duplicate")


@lru_cache(maxsize=1)
def rules() -> dict[str, Any]:
    data = yaml.safe_load(contract_schema(CONTRACT).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("closing_lists"), dict):
        raise ValueError(f"{CONTRACT} holds no closing_lists mapping")
    return {**data["closing_lists"], "kept_off": data["closing_list_kept_off"], "answers": data["closing_list_answers"]}


def folder() -> str:
    return str(rules()["list_path"]).split("<date>")[0]


def text_of(row: dict[str, Any]) -> str:
    other = row.get("other")
    rows = [row, other] if isinstance(other, dict) else [row]
    return "\n".join(str(r.get(k) or "") for r in rows for k in ("title", "file", "context", "acceptance"))


def kept_off(row: dict[str, Any], tags: list[str], other_tags: tuple[str, ...] = ()) -> list[str]:
    """Why this rec, or the one that covers it, may not stand on a list. private.py adds the values only a mask finds."""
    r = rules()
    why = []
    allowed = r["kept_off"]["any_priority_but"]
    for rec in (row, row.get("other")):
        if isinstance(rec, dict) and rec.get("priority") not in allowed:
            why.append(f"priority {rec.get('priority')} of {rec.get('id')} is not one of {', '.join(allowed)}")
    text = text_of(row)
    word = re.search(r["kept_off"]["security_words"], "\n".join([text, *tags, *other_tags]))
    if word:
        why.append(f"it reads as security work ({word.group(0)!r})")
    private = [name for name, pattern in r["kept_off"]["private_values"].items() if re.search(pattern, text)]
    if private:
        why.append(f"its text holds a value that may not be public ({', '.join(private)})")
    held = sorted(set(tags) & set(r["kept_off"]["tags"]))
    if held:
        why.append(f"it carries the tag {', '.join(held)}")
    if len(text) > r["limits"]["max_text_chars"]:
        why.append(f"its text is over {r['limits']['max_text_chars']} characters")
    return why


def _row_problems(row: Any) -> list[str]:
    r = rules()
    if not isinstance(row, dict):
        return ["a row is not a mapping"]
    name = str(row.get("id"))
    claim = row.get("claim")
    needs = claim in NEEDS_OTHER
    wanted = set(r["shape"]["row"]) | ({"other"} if needs else set())
    if set(row) != wanted:
        return [f"{name}: keys are not exactly {', '.join(sorted(wanted))}"]
    out = []
    if not REC_RE.fullmatch(name):
        out.append(f"{name}: not a rec id")
    if claim not in r["shape"]["claims"]:
        out.append(f"{name}: claim {claim!r} is not one of {', '.join(r['shape']['claims'])}")
    if any(not isinstance(row[k], str) for k in STORED) or not row["title"] or not row["context"]:
        out.append(f"{name}: title and context hold text, file and acceptance text or an empty string")
    other = row.get("other")
    if needs and (
        not isinstance(other, dict)
        or set(other) != set(OTHER)
        or any(not isinstance(v, str) for v in other.values())
        or not REC_RE.fullmatch(other["id"])
        or other["id"] == name
    ):
        out.append(f"{name}: other names no second rec with {', '.join(OTHER)}")
    elif isinstance(other, dict) and claim == "duplicate" and other["status"] != r["open_status"]:
        out.append(f"{name}: {other['id']}, the rec that would keep the work, is not open")
    return out or [f"{name}: {why}" for why in kept_off(row, [])]


def problems(doc: Any, stem: str | None = None) -> list[str]:
    """Everything wrong with a parsed list; empty when it is usable."""
    r = rules()
    if not isinstance(doc, dict) or set(doc) != set(r["shape"]["top_level"]):
        return [f"the list's keys are not exactly {', '.join(r['shape']['top_level'])}"]
    out = []
    if doc["schema_version"] != r["shape"]["schema_version"]:
        out.append(f"schema_version is not {r['shape']['schema_version']}")
    try:
        day = date.fromisoformat(str(doc["date"])).isoformat()
    except ValueError:
        out.append(f"date {doc['date']!r} is no date")
    else:
        if stem is not None and day != stem:
            out.append(f"date {day} is not the file's name {stem}")
    recs = doc["recs"]
    if not isinstance(recs, list) or not recs:
        return [*out, "recs is not a list with at least one row"]
    if len(recs) > r["limits"]["max_recs"]:
        out.append(f"{len(recs)} recs, over the limit of {r['limits']['max_recs']}")
    ids = [str(x.get("id")) for x in recs if isinstance(x, dict)]
    twice = sorted({i for i in ids if ids.count(i) > 1})
    if twice:
        out.append(f"listed twice: {', '.join(twice)}")
    for row in recs:
        out += _row_problems(row)
    kept = {str(x["other"].get("id")) for x in recs if isinstance(x, dict) and isinstance(x.get("other"), dict)}
    both = sorted(kept & set(ids))
    if both:
        out.append(f"{', '.join(both)} would keep another rec's work, so it may not be on the same list")
    return out


def parse(text: str, stem: str | None = None) -> dict[str, Any]:
    """The list, or ValueError naming what is wrong with it."""
    try:
        if any(isinstance(e, yaml.AliasEvent) or getattr(e, "anchor", None) for e in yaml.parse(text, Loader=yaml.SafeLoader)):
            raise ValueError("the list holds an alias or anchor")
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError("the list does not parse") from exc
    found = problems(doc, stem)
    if found:
        raise ValueError("; ".join(found))
    # The screen reads the parsed rows, so the file may hold nothing else: no comment, no repeated key, no other spelling.
    if text != dump(str(doc["date"]), doc["recs"]):
        raise ValueError("the file is not the text that make writes")
    return doc


def dump(day: str, rows: list[dict[str, Any]]) -> str:
    doc = {"schema_version": rules()["shape"]["schema_version"], "date": day, "recs": rows}
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=10**6)
