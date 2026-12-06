"""Blind packets of a dual-run read-back: claims of both lanes under neutral ids, the key kept apart (rec-5994)."""

from __future__ import annotations

import hashlib
import http.client
import json
import random
import re
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.personas.dual_run import pairing, plan_pairing, records
from scripts.personas.dual_run.judge import Finding, Review
from scripts.personas.dual_run.judge import judge as judge_fn
from scripts.personas.findings_record import REDACTED, SAFE

HANDLED = ("break", "divergent_high", "actions_only_high", "under_graded")
STEP1_STATUSES = ("unjudgeable_claim", "no_decisive_claim", "outcome_mismatch")
TitleOf = Callable[[str, str, str, str], str | None]
_LEAD = re.compile(r"^[\s:\-*`|)\]]+")
UNKNOWN_ANCHOR = "unknown"
PREFIX = {"plan_critic": "pc", "code_reviewer": "cr"}


_MARKERS = re.compile(
    r"\b(?:blocking|nit|mechanical|judge?ment|anchors?|scope|context|verification_plan|cites?)\b", re.IGNORECASE
)
_CODE_LIKE = re.compile(
    r"`[^`]*`|\b\w*_\w*\b|\banchors?\b[:\s]*(?:`[^`]*`|\"[^\"]*\"|\S+)(?:\s*[/,(]?\s*(?:`[^`]*`|\"[^\"]*\"))*", re.IGNORECASE
)
_PLAN_PATH = re.compile(r"[\w./\-]+(?:\[[^\]]*\])+|[\w.\-]+/[\w./\-]+")


class PacketError(RuntimeError):
    """A typed refusal; the message is a class word, never finding text."""


def clean_anchor(anchor: str | None) -> str:
    """findings_record's own clean rule, applied to both lanes alike so an anchor's shape cannot tell the lane."""
    return anchor if anchor and SAFE.fullmatch(anchor) else REDACTED


def anchor_of(finding: Finding) -> str:
    if finding.anchor:
        return finding.anchor
    return f"{finding.file}:{finding.line}" if finding.file and finding.line is not None else finding.file


_LABEL = re.compile(r"^\s*[-*]\s*(?:\*\*[^*]+\*\*\s*)?")
_CRITIQUE_ID = re.compile(r"[A-Z]{2,6}[0-9]{1,2}-[0-9]{2}")
_DEFINING = re.compile(r"^\s*(?:\d+[.)]\s*)?(?:[-*]\s*)?(?:\*\*)?\s*$")


def token(text: str) -> re.Pattern[str]:
    """The whole-token boundary shared by the title reader and tells: no letter, digit, '-' or '_' on either side."""
    return re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(text)}(?![A-Za-z0-9_-])")


def lookup_prefix(finding_id: str) -> str | None:
    """The part of a result id before its first ':', the in-session critic's <id>:<anchor> form; None without one."""
    head = finding_id.split(":", 1)[0] if ":" in finding_id else ""
    return head or None


def result_ids(text: str) -> list[str]:
    """Every id on the text's PERSONA_RESULT (or raw JSON) lines."""
    out: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith(("PERSONA_RESULT", "{")):
            out += re.findall(r'"id"\s*:\s*"([^"]*)"', line)
    return out


def _carries_other_id(line: str, needle: str, others: set[str]) -> bool:
    if _CRITIQUE_ID.search(line):
        return True
    shape = re.sub(r"\d+", r"\\d+", re.escape(needle))
    if any(m.group(0) != needle for m in re.finditer(shape, line)):
        return True
    return any(token(o).search(line) for o in others if o and o != needle)


def _following_text(prose: list[str], at: int, needle: str = "", others: set[str] | None = None) -> str | None:
    """The claim text under a marker-only title line: the next non-empty line, its bullet and bold label removed."""
    for line in prose[at + 1 : at + 4]:
        if not line.strip():
            continue
        if needle and _carries_other_id(line, needle, others or set()):
            return None
        text = _LABEL.sub("", line).strip()
        return text if has_claim_text(text) else None
    return None


def _definitional(line: str, at: re.Match[str]) -> bool:
    """True when the id stands at a bullet or bold start, or is followed by ':' or ' ('."""
    return bool(_DEFINING.match(line[: at.start()])) or line[at.end() :].startswith((":", " ("))


def title_from_text(text: str | None, finding_id: str | None, lane: str) -> str | None:
    """The raw title: an Actions '- <id>: <title>' line, or the rest of the in-session line defining the lookup id.

    The lookup id is the finding id when a prose line holds it, else (a ':' id, unique among the result ids' prefixes) its
    part before the first ':', found only as a whole token in definitional position (never the first-line fallback).
    """
    if not text or not finding_id:
        return None
    if lane == "actions":
        found = re.search(rf"^\s*[-*]\s*{re.escape(finding_id)}\s*:\s*(.+)$", text, re.MULTILINE)
        return found.group(1).strip() or None if found else None
    prose = [ln for ln in text.splitlines() if not ln.lstrip().startswith(("{", '"', "PERSONA_RESULT"))]
    ids = result_ids(text)
    others = {i for i in ids if i != finding_id} | {q for i in ids if i != finding_id if (q := lookup_prefix(i))}
    hits = []
    for n, line in enumerate(prose):
        at = re.search(rf"(?<![\w./-]){re.escape(finding_id)}(?:-\d+)?(?!\w|:\w)", line)
        if at:
            hits.append((n, line, at))
    needle = finding_id
    if not hits:
        prefix = lookup_prefix(finding_id)
        if not prefix or finding_id not in ids or sum(lookup_prefix(i) == prefix for i in set(ids)) > 1:
            return None
        for n, line in enumerate(prose):
            at = token(prefix).search(line)
            if at and _definitional(line, at):
                hits.append((n, line, at))
        needle = prefix
        hits = hits[:1]
        if not hits:
            return None
    n, line, at = next((h for h in hits if _definitional(h[1], h[2])), hits[0])
    rest = _LEAD.sub("", line[at.end() :]).strip()
    if has_claim_text(rest):
        return rest
    return _following_text(prose, n, needle, others) or None


def has_claim_text(raw: str | None) -> bool:
    """False when a raw title is only severity markers and anchors, with no words of the claim itself."""
    if not raw:
        return False
    rest = _MARKERS.sub(" ", _PLAN_PATH.sub(" ", _CODE_LIKE.sub(" ", raw)))
    return bool(re.search(r"[A-Za-z]{3,}", rest))


def step1_reason(kind: str, subject: str, collision: bool, status: str | None) -> str | None:
    """The undecided reason decided before the table, in the contract's fixed order."""
    if subject == REDACTED:
        return "masked_subject"
    if collision:
        return "name_collision"
    if kind not in HANDLED:
        return "unhandled_kind"
    return status if status in STEP1_STATUSES else None


def _input_id(persona: str, pr: Any, head: Any, row: Any) -> str:
    key = head.subject_key if row.subject_key == "plan_blob" and head.subject_key else head.sha
    return f"{PREFIX.get(persona, persona[:2])}{pr.number}-{key[:12]}"


class _Input:
    def __init__(self, plan_path: str | None) -> None:
        self.plan_path = plan_path
        self.heads: list[str] = []
        self.claims: list[dict[str, Any]] = []
        self.by_shape: dict[tuple[str, str, str], int] = {}
        self.by_subject: dict[tuple[str, str], int] = {}

    def add_head(self, head: Any, reviews: dict[str, Review], title_of: TitleOf) -> None:
        if head.sha in self.heads:
            return
        self.heads.append(head.sha)
        for lane, review in reviews.items():
            for found in review.findings:
                anchor = clean_anchor(anchor_of(found))
                anchor = UNKNOWN_ANCHOR if anchor == REDACTED else anchor
                raw = title_of(lane, head.sha, review.run_ref, found.finding_id or "")
                if not has_claim_text(raw):
                    continue
                raw = str(raw)
                shape = (lane, anchor, raw)
                if shape not in self.by_shape:
                    self.by_shape[shape] = len(self.claims)
                    self.claims.append(
                        {"lane": lane, "anchor": anchor, "severity": found.severity, "raw_title": raw, "refs": []}
                    )
                k = self.by_shape[shape]
                self.claims[k]["refs"].append([review.run_ref, found.finding_id])
                self.by_subject[(lane, pairing._subject(found))] = k

    def claim_of(self, lane: str, finding: Finding) -> int | None:
        return self.by_subject.get((lane, pairing._subject(finding)))


def _decisive(kind: str, subject: str, ref: Any, cand: Any, row: Any) -> tuple[str, list[tuple[str, Finding]]]:
    """(status, decisive (lane, finding) pairs): break and divergent_high recompute judge.judge's unmatched_in_session."""
    if kind in ("break", "divergent_high"):
        result = judge_fn(ref, cand, row)
        if result.outcome != kind:
            return "outcome_mismatch", []
        return "judge", [("in_session", f) for f in result.unmatched_in_session]
    lane, review = ("actions", cand) if kind == "actions_only_high" else ("in_session", ref)
    return "judge", [(lane, f) for f in review.findings if pairing._subject(f) == subject]


def build_fetch(
    persona: str,
    prs: list[Any],
    ctx: pairing.Context,
    items: list[dict[str, str]],
    title_of: TitleOf,
    recorded: set[str],
    excludes: set[str],
    registration_sha256: str,
) -> dict[str, Any]:
    """Phase one, pure: the judged inputs with raw titles, and one status per read-back item."""
    row = ctx.row
    by_number = {str(p.number): p for p in prs}
    names = Counter(records.record_name(i["head_sha"], i["subject"]) for i in items)
    for number in {i["change_id"] for i in items if i["change_id"] in by_number}:
        pairing.pair_pr(by_number[number], ctx)
    inputs: dict[str, _Input] = {}
    out_items: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        name = records.record_name(item["head_sha"], item["subject"])
        pr = by_number.get(item["change_id"])
        head = next((h for h in pr.heads if h.sha == item["head_sha"]), None) if pr else None
        entry: dict[str, Any] = {
            **item,
            "index": index,
            "name": name,
            "collision": names[name] > 1,
            "input": None,
            "decisive": [],
        }
        status = "judge"
        if item["head_sha"][:12] in excludes:
            status = "excluded"
        elif pr is None or head is None:
            status = "outcome_mismatch"
        elif pr.state == "open":
            status = "open"
        elif name in recorded:
            status = "already_recorded"
        else:
            status = step1_reason(item["kind"], item["subject"], entry["collision"], None) or "judge"
        if status == "judge":
            assert pr is not None and head is not None
            ref = pairing.in_session_side(head, require_clean=pairing.require_clean(row))[0]
            cand = pairing.actions_review(head)
            if ref is None or cand is None:
                status = "outcome_mismatch"
            else:
                status, found = _decisive(item["kind"], item["subject"], ref, cand, row)
                if status == "judge" and not found:
                    status = "no_decisive_claim"
                if status == "judge":
                    key = _input_id(persona, pr, head, row)
                    paths = plan_pairing.plan_paths(pr.changed_paths) if row.unit == "plan_pr" else []
                    plan = paths[0] if paths else None
                    box = inputs.setdefault(key, _Input(plan))
                    box.add_head(head, {"in_session": ref, "actions": cand}, title_of)
                    entry["input"] = key
                    ks = [box.claim_of(lane, f) for lane, f in found]
                    if any(k is None for k in ks):
                        status = "unjudgeable_claim"
                    entry["decisive"] = sorted({k for k in ks if k is not None})
        entry["status"] = status
        out_items.append(entry)
    return {
        "persona": persona,
        "registration_sha256": registration_sha256,
        "excludes": sorted(excludes),
        "inputs": {
            k: {"plan_path": v.plan_path, "heads": v.heads, "head_sha": v.heads[-1], "claims": v.claims}
            for k, v in inputs.items()
        },
        "items": out_items,
    }


def assign_tokens(fetch: dict[str, Any], seed: str) -> dict[str, dict[str, str]]:
    """Neutral tokens for each distinct (raw title, anchor), in seeded order; returns token -> {title, anchor}."""
    shapes = sorted({(c["raw_title"], c["anchor"]) for box in fetch["inputs"].values() for c in box["claims"]})
    random.Random(f"{seed}:tokens").shuffle(shapes)
    token_of = {shape: f"t{n}" for n, shape in enumerate(shapes, 1)}
    for box in fetch["inputs"].values():
        for claim in box["claims"]:
            claim["token"] = token_of[(claim["raw_title"], claim["anchor"])]
    return {tok: {"title": t, "anchor": a} for (t, a), tok in token_of.items()}


def write_packets(fetch: dict[str, Any], titles: dict[str, str], seed: str, out: Path) -> dict[str, Any]:
    """Phase two: refuse unless every claim has a normalised title, then write packets and return the key."""
    persona = fetch["persona"]
    missing = [
        c["token"] for box in fetch["inputs"].values() for c in box["claims"] if not str(titles.get(c["token"], "")).strip()
    ]
    if missing:
        raise PacketError("missing_normalised_title")
    key_inputs: dict[str, Any] = {}
    for input_id, box in sorted(fetch["inputs"].items()):
        order = list(range(len(box["claims"])))
        random.Random(f"{seed}:{input_id}").shuffle(order)
        claims, key_claims = [], {}
        for pos, k in enumerate(order, 1):
            claim, cid = box["claims"][k], f"C{pos}"
            title = str(titles[claim["token"]]).strip()
            claims.append({"claim_id": cid, "anchor": claim["anchor"], "claimed_severity": claim["severity"], "title": title})
            key_claims[cid] = {
                **{f: claim[f] for f in ("lane", "anchor", "severity", "raw_title", "refs")},
                "title": title,
                "k": k,
            }
        folder = out / "packets" / persona
        folder.mkdir(parents=True, exist_ok=True)
        packet = {"input": input_id, "plan_path": box["plan_path"], "head_sha": box["head_sha"], "claims": claims}
        (folder / f"{input_id}.json").write_text(json.dumps(packet, indent=1, sort_keys=True), encoding="utf-8")
        key_inputs[input_id] = {
            "plan_path": box["plan_path"],
            "head_sha": box["head_sha"],
            "heads": box["heads"],
            "claims": key_claims,
        }
    cid_of = {i: {c["k"]: cid for cid, c in v["claims"].items()} for i, v in key_inputs.items()}
    items = [
        {**it, "decisive": [cid_of[it["input"]][k] for k in it["decisive"]] if it["input"] else []} for it in fetch["items"]
    ]
    key = {
        "persona": persona,
        "seed": seed,
        "registration_sha256": fetch["registration_sha256"],
        "inputs": key_inputs,
        "items": items,
    }
    (out / f"key-{persona}.json").write_text(json.dumps(key, indent=1, sort_keys=True), encoding="utf-8")
    return key


class ActionsTexts:
    """Check-run texts of the verdict App by head and run_ref (the only source of Actions titles)."""

    def __init__(self, get: Callable[[str], tuple[int, bytes]], repo: str, app_id: int) -> None:
        self.get, self.repo, self.app_id = get, repo, app_id
        self.cache: dict[str, dict[str, str]] = {}

    def text(self, head: str, run_ref: str) -> str | None:
        from scripts.persona_contracts import findings_read
        from scripts.personas import findings_record

        if head not in self.cache:
            best: dict[str, tuple[int, str]] = {}
            for check in findings_read._paged(
                self.get, f"/repos/{self.repo}/commits/{head}/check-runs?filter=all", "check_runs"
            ):
                if (check.get("app") or {}).get("id") != self.app_id or not str(check.get("name")).startswith(
                    findings_read.CHECK_PREFIX
                ):
                    continue
                text = str((check.get("output") or {}).get("text") or "")
                record = findings_record.parse(text)
                ref = str(record.get("run_ref")) if record else None
                if ref and (ref not in best or check["id"] > best[ref][0]):
                    best[ref] = (check["id"], text)
            self.cache[head] = {ref: text for ref, (_i, text) in best.items()}
        return self.cache[head].get(run_ref)


class InSessionTexts:
    """Masked final texts of in-session runs by run_ref (Decision 239), cached under <dir>/texts/, each fetch retried."""

    def __init__(self, named: Any, content: Any, keys: set[str], days: tuple[str, str], cache: Path) -> None:
        self.named, self.content, self.keys, self.days, self.cache_dir = named, content, keys, days, cache
        self.index: dict[str, tuple[str, list[dict[str, Any]]]] | None = None

    def _build(self) -> dict[str, tuple[str, list[dict[str, Any]]]]:
        from scripts.persona_contracts import findings_read
        from scripts.telemetry_verify import rows as tree_rows

        index: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        for day in findings_read._days(*self.days):
            for root in self.named("telemetry_root_sessions", day_from=day, day_to=day):
                tables = tree_rows.decode_rows(tree_rows.read_tree(self.named, str(root["session_id"])))
                for agent in tables.get("telemetry_agents", []):
                    if agent.get("agent_type") not in self.keys or not agent.get("observation_id"):
                        continue
                    child = str(agent["session_id"])
                    mine = [t for t in tables.get("telemetry_transcripts", []) if str(t.get("session_id")) == child]
                    index.setdefault(str(agent["entity_ref"]), (child, mine))
        return index

    def _final(self, child: str, rows: list[dict[str, Any]]) -> str | None:
        from scripts.persona_contracts import findings_read
        from scripts.persona_contracts.findings import BLOCK_MARKER
        from scripts.telemetry_content import fetch_row

        agent_rows = [r for r in rows if r.get("origin") == "agent" and r.get("purpose") in ("response", "tool_input")]
        agent_rows.sort(key=lambda r: int(r.get("source_ordinal") or 0), reverse=True)
        last: str | None = None
        for row in agent_rows[: findings_read.MAX_FETCH]:
            for attempt in range(3):
                try:
                    text, _env = fetch_row(self.content, child, row["producer"], row["event_id"], int(row["parser_version"]))
                    break
                except Exception:  # noqa: BLE001 -- rec-5913: the reader is flaky; a third failure reads as no text
                    time.sleep(5 * (attempt + 1))
            else:
                continue
            last = findings_read.decode_entry(text)
            if BLOCK_MARKER in last:
                return last
        return last

    def text(self, run_ref: str) -> str | None:
        path = self.cache_dir / f"{hashlib.sha256(run_ref.encode()).hexdigest()[:16]}.txt"
        if path.exists():
            return path.read_text(encoding="utf-8")
        if self.index is None:
            self.index = self._build()
        found = self.index.get(run_ref)
        text = self._final(*found) if found else None
        if text:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return text


def _retrying_fetch_row(original: Callable[..., Any], failures: list[str]) -> Callable[..., Any]:
    """telemetry_content.fetch_row with five attempts per row (rec-5913); a row that never reads returns no text."""

    def fetch(reader: Any, session_id: str, producer: str, event_id: str, parser_version: int) -> Any:
        for attempt in range(5):
            try:
                return original(reader, session_id, producer, event_id, parser_version)
            except Exception:  # noqa: BLE001 -- a flaky reader or proxy, retried; the failure count is reported
                time.sleep(5 * (attempt + 1))
        failures.append(session_id)
        return "", {}

    return fetch


def _cached_in_session(original: Callable[..., Any], cache: Path, failures: list[str]) -> Callable[..., Any]:
    """read_in_session_subjects one day at a time, each day's rows pickled so a restart resumes (all personas share a day)."""
    import pickle

    from scripts.persona_contracts import findings_read

    def read(named: Any, content: Any, day_from: str, day_to: str) -> Any:
        rows: list[Any] = []
        subjects: dict[str, str] = {}
        for day in findings_read._days(day_from, day_to):
            path = cache / f"insession-{day}.pkl"
            if path.exists():
                got = pickle.loads(path.read_bytes())  # noqa: S301 -- written by this function under the pass dir
            else:
                before = len(failures)
                got = original(named, content, day, day)
                if len(failures) == before:
                    cache.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(pickle.dumps(got))
            rows += got[0]
            subjects.update(got[1])
        return rows, subjects

    return read


def fetch_phase(
    directory: Path, persona: str, readback: Path, excludes: set[str], seed: str, profile: str | None
) -> dict[str, Any]:
    """Phase one with IO: re-read the window's facts, then write fetch-<persona>.json and raw-titles-<persona>.json."""
    import time as _time

    from scripts.persona_contracts import findings_read
    from scripts.personas.dual_run import __main__ as tool

    doc = json.loads(readback.read_text(encoding="utf-8"))
    if not isinstance(doc.get("registration_sha256"), str):
        raise PacketError("readback_lacks_registration")
    import scripts.telemetry_content as content_reader
    from scripts.persona_contracts import findings_read as reader

    failures: list[str] = []
    original, original_read = content_reader.fetch_row, reader.read_in_session_subjects
    content_reader.fetch_row = _retrying_fetch_row(original, failures)
    reader.read_in_session_subjects = _cached_in_session(original_read, directory / "cache", failures)
    try:
        for attempt in range(4):
            try:
                win = tool.window_facts(persona, doc["window"]["day_from"], doc["window"]["day_to"], profile)
                break
            except (OSError, TimeoutError, http.client.HTTPException) as exc:  # a dropped proxy connection, not a result
                if attempt == 3:
                    raise PacketError("network_unavailable") from exc
                _time.sleep(10 * (attempt + 1))
    finally:
        content_reader.fetch_row = original
        reader.read_in_session_subjects = original_read
    recorded = records.load_records(
        win.git, persona, until=_time.time(), epoch_time=win.reg.records_epoch_time, disposition=win.reg.row.disposition
    ).names
    actions = ActionsTexts(tool._github_get, win.repo, win.app_id)
    in_session = InSessionTexts(
        win.named,
        win.content,
        {findings_read._registry_keys()[persona]},
        (win.lookback, win.through),
        directory / "texts" / persona,
    )

    def title_of(lane: str, head: str, run_ref: str, finding_id: str) -> str | None:
        text = actions.text(head, run_ref) if lane == "actions" else in_session.text(run_ref)
        return title_from_text(text, finding_id, lane)

    fetch = build_fetch(persona, win.prs, win.ctx, doc["undisposed"], title_of, recorded, excludes, doc["registration_sha256"])
    raw = assign_tokens(fetch, seed)
    fetch["fetch_failures"] = len(failures)
    (directory / f"fetch-{persona}.json").write_text(json.dumps(fetch, indent=1, sort_keys=True), encoding="utf-8")
    (directory / f"raw-titles-{persona}.json").write_text(json.dumps(raw, indent=1, sort_keys=True), encoding="utf-8")
    return fetch
