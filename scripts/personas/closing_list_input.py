"""The closing_list_reviewer input provider and what its check says about each rec
(docs/contracts/personas/closing_list_reviewer.yaml; docs/contracts/recommendation-relevance.yaml closing_lists).

Pure: no network and no token. The list is read from the head snapshot as data; everything it is judged against is main's.
The recs' own tests are a blob of their own, so the reviewer can write down what a rec asks for before it reads its test.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from scripts.closing_list import answers, document, evidence
from scripts.personas import execute, materialise, resolve_pr, route, shown_text, snapshot
from scripts.personas.materialise import Unusable
from scripts.session.merge_checks import CLOSING_LIST_RE

CONTRACT = "docs/contracts/personas/closing_list_reviewer.yaml"
ANSWERS_PREFIX = "<!-- persona-verdict-answers v1 "
ANSWERS_RE = re.compile(re.escape(ANSWERS_PREFIX) + r"(\{.*\}) -->")
WHY_CHARS = 300
_UNREAD = ("title", "file", "context")


def new_list(names: list[str], main_root: Path) -> str:
    """The one list the change adds: a list file at its head that main does not hold."""
    added = [n for n in names if CLOSING_LIST_RE.fullmatch(n) and not (main_root / n).exists()]
    if len(added) != 1:
        raise Unusable("input_unusable", f"the change adds {len(added)} closing lists, not one")
    return added[0]


def _rows(doc: dict[str, Any], keys: tuple[str, ...], other_keys: tuple[str, ...]) -> str:
    out = []
    for row in doc["recs"]:
        shown = {"rec": row["id"], **{k: row[k] for k in keys}}
        if "other" in row:
            shown["other"] = {k: row["other"][k] for k in other_keys}
        out.append(json.dumps(shown, ensure_ascii=False, indent=1))
    return "[\n" + ",\n".join(out) + "\n]"


def _search_hits(base: Path, doc: dict[str, Any]) -> str:
    wanted = {}
    for r in doc["recs"]:
        named = evidence.terms_of(r["title"], r["file"], r["context"])
        wanted[r["id"]] = list(dict.fromkeys([*named, *evidence.other_forms(named)]))
    hits = evidence.files_naming(base, [t for terms in wanted.values() for t in terms])
    kept = evidence.counted(hits)
    out = []
    for rec, terms in wanted.items():
        files = {t: [f"{p}:{n}: {line}" for p, (n, line) in sorted(kept[t].items())] for t in terms if t in kept}
        common = [t for t in terms if t not in kept]
        out.append(json.dumps({"rec": rec, "named_in": files, "too_common": common}, ensure_ascii=False, indent=1))
    return "[\n" + ",\n".join(out) + "\n]"


def build(root: Path, ctx: dict[str, Any]) -> dict[str, Any]:
    base = Path(execute.trusted_root(ctx.get("base_root")))
    folder = root / document.folder()
    names = sorted(document.folder() + p.name for p in folder.iterdir()) if folder.is_dir() else []
    rel = new_list(names, base)
    try:
        raw = snapshot.read_bytes(root, rel)
        text = raw.decode("utf-8") if raw is not None else ""
        doc = document.parse(text, Path(rel).stem)
    except (snapshot.SnapshotRefused, UnicodeDecodeError, ValueError) as exc:
        raise Unusable("input_unusable", f"the closing list is not usable: {exc}") from exc
    return {
        "recs": _rows(doc, ("claim", "priority", *_UNREAD), ("id", "status", "title", "context")),
        "closing_tests": _rows(doc, ("acceptance",), ("id", "acceptance")),
        "search_hits": _search_hits(base, doc),
    }


def machine_line(rel: str, found: list[answers.Answer]) -> str:
    record = {"list": rel, "answers": {a.rec: a.answer for a in found}}
    return ANSWERS_PREFIX + shown_text.machine_json(record, sort_keys=True, separators=(",", ":")) + " -->"


def report(root: Path, rel: str, text: str, output: dict[str, Any]) -> list[str]:
    """The machine line, then the readable lines, of the answers code works out from a schema-valid result."""
    found = answers.work_out(root, document.parse(text, Path(rel).stem), output)
    counts = {v: sum(a.answer == v for a in found) for v in (answers.CLOSE, answers.NEEDS_NEW_TEST, answers.STAYS_OPEN)}
    lines = [", ".join(f"{k.replace('_', ' ')}: {n}" for k, n in counts.items())]
    lines += [f"- {a.rec} {a.answer.replace('_', ' ')}: {' '.join(a.why.split())[:WHY_CHARS]}" for a in found]
    return [machine_line(rel, found), *lines]


def answers_text(root: Path, resolution: dict[str, Any], output: dict[str, Any], repo: str, token: str | None) -> str:
    """The answers for a check's text, its machine line first; the list is read at the head commit, as data."""
    head = resolution["head_sha"]
    listed = resolve_pr.get_json(f"/repos/{repo}/contents/{document.folder().rstrip('/')}?ref={head}", token)
    rel = new_list([str(f.get("path")) for f in listed if isinstance(f, dict)], root)
    text = route._fetch_text(repo, rel, head, token)  # noqa: SLF001 -- the one reader of a file at a head
    if text is None:
        raise RuntimeError("the closing list could not be read at the head commit")
    return "\n".join(report(root, rel, text, output))


materialise.PROVIDERS["closing_list_reviewer"] = build
shown_text.REPORTS["closing_list_reviewer"] = answers_text
