"""Evidence gate of the disposition pass: a mechanical check of the judge's cited facts at each input's head (rec-5994)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from scripts.personas.dual_run import registration

RUBRIC = "2026-12-04.1"
PERSONAS = ("plan_critic", "code_reviewer")
MARKS = ("holds_blocking", "holds_nit", "not", "either", "cannot")
HOLDS = ("holds", "not", "either", "cannot")
KINDS = ("present", "absent", "path_exists", "path_absent")
CRITIQUE_SHAPE = "[A-Z]{2,6}[0-9]{1,2}-[0-9]{2}"
_HEX40 = re.compile(r"[0-9a-f]{40}")
_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_PAGER": "cat"}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def row_of(root: Path, persona: str) -> Any:
    return registration.parse_row((root / registration.PATH).read_text(encoding="utf-8"), persona)


def severity_class(severity: str | None, row: Any) -> str | None:
    """blocking, nit or None for a claim severity read against the row's severity sets."""
    for name, entries in (("blocking", row.blocking_severities), ("nit", row.nit_severities)):
        for entry in entries:
            if severity == (entry.get("severity") if isinstance(entry, dict) else entry):
                return name
    return None


def mark_of(judged: dict[str, Any], row: Any) -> str:
    """One of the five marks from the judge's holds and severity."""
    holds = judged.get("holds")
    if holds == "holds":
        return {"blocking": "holds_blocking", "nit": "holds_nit"}.get(
            severity_class(judged.get("severity"), row) or "", "cannot"
        )
    return holds if holds in ("not", "either") else "cannot"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/nonexistent", **_ENV}
    return subprocess.run(["git", *args], cwd=root, capture_output=True, env=env, check=False)


def _norm(text: str) -> str:
    return " ".join(text.split())


def _text_pattern(text: str) -> re.Pattern[str]:
    parts = [re.escape(p) for p in _norm(text).split("[finding-ref]")]
    return re.compile(CRITIQUE_SHAPE.join(parts))


def _safe_path(path: Any) -> bool:
    if not isinstance(path, str) or not path.strip() or path.startswith(("-", "/")) or "\x00" in path or "\n" in path:
        return False
    return ".." not in path.split("/")


def fact_holds(root: Path, head: str, fact: dict[str, Any]) -> bool:
    """Evaluate one declarative fact at the head with fixed argument lists; anything malformed is unverified."""
    kind, path = fact.get("kind"), fact.get("path")
    if kind not in KINDS or not _safe_path(path) or not _HEX40.fullmatch(head):
        return False
    spec = f"{head}:{path}"
    if kind in ("path_exists", "path_absent"):
        exists = _git(root, "cat-file", "-e", spec).returncode == 0
        return exists if kind == "path_exists" else not exists
    text = fact.get("text")
    if not isinstance(text, str) or not text.strip():
        return False
    typed = _git(root, "cat-file", "-t", spec)
    if typed.returncode != 0 or typed.stdout.strip() != b"blob":
        return False
    blob = _git(root, "cat-file", "blob", spec)
    if blob.returncode != 0:
        return False
    found = _text_pattern(text).search(_norm(blob.stdout.decode("utf-8", errors="replace"))) is not None
    return found if kind == "present" else not found


def head_present(root: Path, head: Any) -> bool:
    return (
        isinstance(head, str)
        and bool(_HEX40.fullmatch(head))
        and _git(root, "cat-file", "-e", f"{head}^{{commit}}").returncode == 0
    )


def _sha(*paths: Path) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode())
        digest.update(path.read_bytes() if path.exists() else b"-")
    return digest.hexdigest()


def digest(directory: Path) -> str:
    """sha256 over judgements, cards, packets and key per persona plus titles.json."""
    out = hashlib.sha256()
    for persona in PERSONAS:
        for folder in ("judgements", "cards", "packets"):
            for path in sorted((directory / folder / persona).glob("*.json")):
                out.update(f"{folder}/{persona}/{path.name}".encode())
                out.update(path.read_bytes())
        key = directory / f"key-{persona}.json"
        out.update(key.read_bytes() if key.exists() else b"-")
    titles = directory / "titles.json"
    out.update(titles.read_bytes() if titles.exists() else b"-")
    return out.hexdigest()


def _input_digest(directory: Path, persona: str, input_id: str) -> str:
    return _sha(directory / "cards" / persona / f"{input_id}.json", directory / "judgements" / persona / f"{input_id}.json")


class _Tally:
    def __init__(self) -> None:
        self.stats: dict[str, dict[str, Any]] = {
            p: {m: {"marks": 0, "verified": 0, "unverified": 0, "demoted": 0, "verified_by_kind": {}} for m in MARKS}
            for p in PERSONAS
        }


def _refs_of(mark: dict[str, Any]) -> list[Any] | None:
    """The evidence refs a mark must carry: one for holds and not, two distinct for either, none for cannot."""
    holds = mark.get("holds")
    if holds == "cannot":
        return []
    if holds in ("holds", "not"):
        ref = mark.get("evidence_ref")
        return [ref] if isinstance(ref, str) and ref else None
    refs = mark.get("evidence_refs")
    if isinstance(refs, list) and len(refs) == 2 and all(isinstance(r, str) and r for r in refs) and refs[0] != refs[1]:
        return refs
    return None


def _facts_of(card: dict[str, Any], misses: list[str]) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for fact in card.get("facts") or []:
        if fact.get("id") in facts:
            misses.append("duplicate_fact")
        facts[fact.get("id")] = fact
    return facts


def _count_refs(root: Path, head: str, facts: dict[str, Any], refs: list[Any], bucket: dict[str, Any]) -> bool:
    """Evaluate each cited fact at the head, tally it into the bucket; True when any ref is unverified."""
    bad = False
    for ref in refs:
        ok = fact_holds(root, head, facts[ref])
        bad |= not ok
        bucket["verified" if ok else "unverified"] += 1
        if ok:
            kind = str(facts[ref].get("kind"))
            bucket["verified_by_kind"][kind] = bucket["verified_by_kind"].get(kind, 0) + 1
    return bad


def _check_input(
    directory: Path, root: Path, persona: str, input_id: str, row: Any, tally: _Tally
) -> tuple[list[str], list[str]]:
    """(structural misses, claim ids with an unverified ref) of one input."""
    packet = read_json(directory / "packets" / persona / f"{input_id}.json")
    ids = {c["claim_id"] for c in packet["claims"]}
    head, misses = packet.get("head_sha"), []
    if not head_present(root, head):
        misses.append("head_missing")
    path = directory / "judgements" / persona / f"{input_id}.json"
    if not path.exists():
        return [*misses, "judgement_missing"], []
    judged = read_json(path)
    if judged.get("rubric") != RUBRIC:
        misses.append("rubric")
    marks = judged.get("claims") or {}
    if set(marks) != ids:
        misses.append("claim_set")
    for group in judged.get("groups") or []:
        if not isinstance(group, list) or any(c not in ids for c in group):
            misses.append("group_claim")
    card_path = directory / "cards" / persona / f"{input_id}.json"
    cards = {c["claim_id"]: c for c in read_json(card_path)["cards"]} if card_path.exists() else {}
    unverified: list[str] = []
    for cid in sorted(ids & set(marks)):
        mark = marks[cid]
        facts = _facts_of(cards.get(cid, {}), misses)
        if mark.get("holds") not in HOLDS or (
            mark.get("holds") == "holds" and severity_class(mark.get("severity"), row) is None
        ):
            misses.append("mark")
            continue
        refs = _refs_of(mark)
        if refs is None or any(r == "anchor_quote" or r not in facts for r in refs):
            misses.append("ref")
            continue
        klass = mark_of(mark, row)
        bucket = tally.stats[persona][klass]
        bucket["marks"] += 1
        if _count_refs(root, head, facts, refs, bucket):
            unverified.append(cid)
    return misses, unverified


def gate(directory: Path, root: Path) -> dict[str, Any]:
    """Run the evidence gate over every packet input; writes gate.json with outcome, lists, demotions and the digest."""
    prior_path = directory / "gate.json"
    prior = read_json(prior_path) if prior_path.exists() else {}
    prior_rerun, prior_fail = prior.get("rerun") or {}, prior.get("fail") or {}
    tally, rerun, fail, demoted, stop = _Tally(), dict(prior_rerun), dict(prior_fail), [], []
    structural: list[str] = []
    pending: list[str] = []
    for persona in PERSONAS:
        if not (directory / "packets" / persona).exists():
            continue
        row = row_of(root, persona)
        for packet_file in sorted((directory / "packets" / persona).glob("*.json")):
            input_id = packet_file.stem
            name = f"{persona}/{input_id}"
            here = _input_digest(directory, persona, input_id)
            misses, unverified = _check_input(directory, root, persona, input_id, row, tally)
            if misses:
                structural.append(name)
                if name in prior_fail and prior_fail[name] != here:
                    stop.append(name)
                fail[name] = here
            if unverified:
                if name in prior_rerun and prior_rerun[name] != here:
                    for cid in unverified:
                        demoted.append(f"{name}/{cid}")
                        mark = _class_of(directory, persona, input_id, cid, row)
                        tally.stats[persona][mark]["demoted"] += 1
                else:
                    pending.append(name)
                    rerun[name] = here
    result = "FAIL" if structural else "RERUN" if pending else "PASS"
    out = {
        "result": result,
        "rubric": RUBRIC,
        "structural": structural,
        "stop": stop,
        "rerun_now": pending,
        "rerun": rerun,
        "fail": fail,
        "demoted": sorted(demoted),
        "stats": tally.stats,
        "digest": digest(directory),
    }
    prior_path.write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    return out


def _class_of(directory: Path, persona: str, input_id: str, cid: str, row: Any) -> str:
    doc = read_json(directory / "judgements" / persona / f"{input_id}.json")
    return mark_of(doc["claims"][cid], row)


def require_gate(directory: Path) -> dict[str, Any]:
    """The gate document when it is PASS and its digest matches a fresh one, else ValueError."""
    path = directory / "gate.json"
    doc = read_json(path) if path.exists() else {}
    if doc.get("result") != "PASS":
        raise ValueError("gate_not_passed")
    if doc.get("digest") != digest(directory):
        raise ValueError("gate_stale")
    return doc
