"""config/agents.yaml reconciled against the repository (rec-6100): every model-calling agent surface sits on exactly one
row, and a withheld content policy lives only on an exempt or pending row. validate_capture_review_by (full tier only) reds a
pending row whose review_by has passed (Decision 210 cl.3 precedent)."""

from __future__ import annotations

import ast
import datetime as dt
import re
import subprocess
from pathlib import Path
from typing import Any

from scripts.checks import _common, registry
from scripts.checks._source_roots import source_dirs
from scripts.checks.ci_guards import _persona_llm_signatures as sig
from scripts.decisions_md import bold_status, iter_decision_sections
from scripts.paths import role_rel


def _agents_path() -> Path:
    return Path(role_rel("agents"))


def _capture_path() -> Path:
    return Path(role_rel("capture"))


def _image_path() -> Path:
    return Path(role_rel("persona_image"))


PORTS = Path("docs/contracts/ports.yaml")


def _sources_path() -> Path:
    return Path(role_rel("source_registry"))


DECISIONS = Path("docs/DECISIONS.md")
WORKFLOWS = Path(".github/workflows")
REVIEW_HORIZON_DAYS = 120
TOP_KEYS = ("hosts", "transports", "withheld_vocabulary", "surfaces")
DECISION_CLAUSE = re.compile(r"\d+ cl\.\d+(-\d+)?")
REC_OWNER = re.compile(r"rec-\d+")
WITHHELD = "withheld"


def _load(root: Path, rel: Path) -> Any:
    return sig.load_yaml(root / rel)


def _registry(root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    doc = _load(root, _agents_path())
    if not isinstance(doc, dict):
        return None, [f"{_agents_path().as_posix()}: missing, unparseable or not a mapping"]
    missing = [k for k in TOP_KEYS if not isinstance(doc.get(k), list)]
    if missing:
        return None, [f"{_agents_path().as_posix()}: missing or non-list top-level key(s) {missing}"]
    return doc, []


def _rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in doc["surfaces"] if isinstance(r, dict)]


def _capture(row: dict[str, Any]) -> dict[str, Any]:
    cap = row.get("capture")
    return cap if isinstance(cap, dict) else {}


def exempt_call_sites(root: Path) -> set[str]:
    """call_sites of every exempt row; empty on a missing or malformed registry, never raises."""
    doc, _ = _registry(root)
    if doc is None:
        return set()
    out: set[str] = set()
    for row in _rows(doc):
        if _capture(row).get("state") == "exempt":
            out.update(s.removeprefix("./").rstrip("/") for s in row.get("call_sites") or [] if isinstance(s, str))
    return out


def _adapter_ids(root: Path, port: str) -> set[str]:
    doc = _load(root, PORTS)
    for p in (doc.get("ports") if isinstance(doc, dict) else None) or []:
        if isinstance(p, dict) and p.get("id") == port:
            return {a["id"] for a in p.get("adapters") or [] if isinstance(a, dict) and "id" in a}
    return set()


def _agent_ids(root: Path) -> set[str]:
    src = _load(root, _sources_path())
    ids = {e.get("canonical_id") for e in (src.get("entries") if isinstance(src, dict) else None) or [] if isinstance(e, dict)}
    return {i for i in ids if isinstance(i, str)}


def _persona_registry_key(root: Path, value: str) -> str | None:
    pers = _load(root, sig.PERSONA_INDEX)
    for p in (pers.get("personas") if isinstance(pers, dict) else None) or []:
        if isinstance(p, dict) and p.get("persona") == value and isinstance(p.get("registry_key"), str):
            return p["registry_key"]
    return None


def _agent_problem(root: Path, rid: str, value: object) -> str:
    msg = f"L1 shape: {rid}: agent {value!r} is not a source_registry canonical_id"
    key = _persona_registry_key(root, value) if isinstance(value, str) else None
    return f"{msg} (a persona id; use its registry_key {key!r})" if key else msg


def _decision_status(root: Path, number: str) -> str | None:
    try:
        text = (root / DECISIONS).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for match, block in iter_decision_sections(text):
        if match.group(1) == number:
            found = re.search(r"^status:\s*[\"']?([A-Za-z]+)", block, re.MULTILINE)
            return found.group(1) if found else bold_status(block)
    return None


def _parse_date(value: object) -> dt.date | None:
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def _is_test(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py" or "tests" in rel.split("/")[:-1]


def _py_files(root: Path) -> list[str]:
    """Tracked non-test .py files under the scan roots; a tree with no .git (a test fixture) is walked."""
    if (root / ".git").exists():
        proc = subprocess.run(
            ["git", "ls-files", "-z", "--", *source_dirs(root), ".claude"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        rels = [p for p in proc.stdout.split("\0") if p] if proc.returncode == 0 else []
    else:
        rels = [
            p.relative_to(root).as_posix() for r in (*source_dirs(root), ".claude") for p in sorted((root / r).rglob("*.py"))
        ]
    return sorted(r for r in rels if r.endswith(".py") and not _is_test(r) and (root / r).is_file())


def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8", errors="replace")


def _imports_transport(text: str, transports: set[str]) -> bool:
    if "scripts.llm" not in text and "scripts/llm" not in text:
        return False
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name in transports for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module in transports or any(f"{node.module}.{a.name}" in transports for a in node.names):
                return True
    return False


def _has_withheld(text: str) -> bool:
    if f'"{WITHHELD}"' not in text and f"'{WITHHELD}'" not in text:
        return False
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    return any(isinstance(n, ast.Constant) and n.value == WITHHELD for n in ast.walk(tree))


def _flagged_jobs(root: Path) -> tuple[set[tuple[str, str]], int]:
    variables = sig.llm_secret_variables(root)
    found: set[tuple[str, str]] = set()
    files = sorted((root / WORKFLOWS).glob("*.yml"))
    for wf in files:
        doc = sig.load_yaml(wf)
        jobs = doc.get("jobs") if isinstance(doc, dict) else None
        for name, job in (jobs or {}).items():
            steps = [s for s in (job.get("steps") if isinstance(job, dict) else None) or [] if isinstance(s, dict)]
            if any(sig.is_llm_step(s, root, variables) for s in steps):
                found.add((f"{WORKFLOWS.as_posix()}/{wf.name}", str(name)))
    return found, len(files)


def _shape_problems(root: Path, doc: dict[str, Any], today: dt.date) -> list[str]:
    out: list[str] = []
    hosts = set(map(str, doc["hosts"]))
    persona_hosts, adapters, agents = (
        _adapter_ids(root, "persona_compute_host"),
        _adapter_ids(root, "session_capture"),
        _agent_ids(root),
    )
    seen: set[str] = set()
    for row in doc["surfaces"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            out.append(f"L1 shape: a surfaces row is malformed (needs a string id): {row!r}")
            continue
        rid, cap = row["id"], _capture(row)
        if rid in seen:
            out.append(f"L1 shape: duplicate row id {rid}")
        seen.add(rid)
        if row.get("host") not in hosts:
            out.append(f"L1 shape: {rid}: host {row.get('host')!r} is not in hosts")
        if "persona_host" in row and row["persona_host"] not in persona_hosts:
            out.append(
                f"L1 shape: {rid}: persona_host {row['persona_host']!r} is not a persona_compute_host adapter in ports.yaml"
            )
        if "agent" in row and not (isinstance(row["agent"], str) and row["agent"] in agents):
            out.append(_agent_problem(root, rid, row["agent"]))
        out.extend(_capture_problems(root, rid, cap, adapters, today))
    return out


def _capture_problems(root: Path, rid: str, cap: dict[str, Any], adapters: set[str], today: dt.date) -> list[str]:
    state = cap.get("state")
    if state == "captured":
        names = cap.get("adapters")
        bad = [a for a in names if a not in adapters] if isinstance(names, list) and names else ["<none>"]
        return [f"L1 shape: {rid}: captured adapters {bad} are not session_capture adapters in ports.yaml"] if bad else []
    if state == "exempt":
        decision = cap.get("decision")
        if not isinstance(decision, str) or not DECISION_CLAUSE.fullmatch(decision):
            return [f"L1 shape: {rid}: exempt decision {decision!r} is not 'NNN cl.N'"]
        out: list[str] = []
        status = _decision_status(root, decision.split(" ", 1)[0])
        if status is None:
            out.append(f"L1 shape: {rid}: Decision {decision} has no '## Decision N:' header in docs/DECISIONS.md")
        elif not status.startswith("Decided"):
            out.append(f"L1 shape: {rid}: Decision {decision} status is {status!r}, not Decided")
        out += [
            f"L1 shape: {rid}: exempt row needs a non-empty {k}"
            for k in ("withholds", "bytes_at")
            if not isinstance(cap.get(k), str) or not cap[k].strip()
        ]
        return out
    if state == "pending":
        out = []
        if not isinstance(cap.get("owner"), str) or not REC_OWNER.fullmatch(cap["owner"]):
            out.append(f"L1 shape: {rid}: pending owner {cap.get('owner')!r} is not rec-NNNN")
        date = _parse_date(cap.get("review_by"))
        if date is None:
            out.append(f"L1 shape: {rid}: pending review_by {cap.get('review_by')!r} is not an ISO date")
        elif (date - today).days > REVIEW_HORIZON_DAYS:
            out.append(f"L1 shape: {rid}: review_by {date} is more than {REVIEW_HORIZON_DAYS} days away")
        return out
    return [f"L1 shape: {rid}: capture.state {state!r} is not captured, exempt or pending"]


def _anchor_problems(root: Path, doc: dict[str, Any]) -> list[str]:
    out: list[str] = []
    rows = _rows(doc)
    flagged, _ = _flagged_jobs(root)
    claimed: dict[tuple[str, str], list[str]] = {}
    for row in rows:
        for ref in row.get("workflows") or []:
            if isinstance(ref, dict):
                claimed.setdefault((str(ref.get("workflow")), str(ref.get("job"))), []).append(str(row.get("id")))
    for key, owners in sorted(claimed.items()):
        if len(owners) > 1:
            out.append(f"L2 workflows: {key[0]} job {key[1]} is on {len(owners)} rows {owners}, expected exactly one")
        if key not in flagged:
            out.append(f"L2 workflows: stale: row {owners[0]} names {key[0]} job {key[1]}, which holds no model-calling step")
    for wf, job in sorted(flagged - set(claimed)):
        out.append(f"L2 workflows: {wf} job {job} holds a model-calling step and is on no row")
    return out


def _module_problems(root: Path, doc: dict[str, Any], files: list[str]) -> list[str]:
    out: list[str] = []
    transports = set(map(str, doc["transports"]))
    importers = {r for r in files if not r.startswith("scripts/llm/") and _imports_transport(_read(root, r), transports)}
    claimed: dict[str, list[str]] = {}
    for row in _rows(doc):
        for mod in row.get("modules") or []:
            claimed.setdefault(str(mod), []).append(str(row.get("id")))
    for mod, owners in sorted(claimed.items()):
        if len(owners) > 1:
            out.append(f"L3 modules: {mod} is on {len(owners)} rows {owners}, expected exactly one")
        if mod not in importers:
            out.append(f"L3 modules: stale: row {owners[0]} names {mod}, which is gone or imports no transport")
    for mod in sorted(importers - set(claimed)):
        out.append(f"L3 modules: {mod} imports a model transport and is on no row")
    return out


def _withheld_problems(root: Path, doc: dict[str, Any], files: list[str]) -> list[str]:
    out: list[str] = []
    vocab = set(map(str, doc["withheld_vocabulary"]))
    allowed: set[str] = set()
    for row in _rows(doc):
        sites = [str(s) for s in row.get("withheld_sites") or []]
        if _capture(row).get("state") in ("exempt", "pending"):
            allowed.update(sites)
        elif sites:
            out.append(f"L4 withheld: row {row.get('id')} is captured but lists withheld_sites {sites}")
    holders = {r for r in files if r not in vocab and _has_withheld(_read(root, r))}
    for rel in sorted(holders - allowed):
        out.append(f'L4 withheld: {rel} holds a "withheld" content policy and is on no exempt or pending row')
    for rel in sorted(allowed - holders):
        out.append(f'L4 withheld: stale: withheld_sites {rel} holds no "withheld" constant')
    return out


def _copy_problems(root: Path, doc: dict[str, Any]) -> list[str]:
    out: list[str] = []
    switch = _load(root, _capture_path())
    entries = [e for e in (switch.get("ci_workflows") if isinstance(switch, dict) else None) or [] if isinstance(e, dict)]
    open_rows = [r for r in _rows(doc) if _capture(r).get("state") in ("exempt", "pending")]
    open_workflows = {str(w.get("workflow")) for r in open_rows for w in r.get("workflows") or [] if isinstance(w, dict)}
    for entry in entries:
        if entry.get("content_policy") == WITHHELD and entry.get("workflow") not in open_workflows:
            out.append(
                f"L4 withheld: capture.yaml ci_workflows {entry.get('workflow')} is withheld and on no exempt or pending row"
            )
    full = {str(e.get("workflow")) for e in entries if e.get("content_policy") == "full"}
    captured = {
        str(w.get("workflow"))
        for r in _rows(doc)
        if r.get("host") == "github_actions"
        and _capture(r).get("state") == "captured"
        and "claude_code_transcript" in (_capture(r).get("adapters") or [])
        for w in r.get("workflows") or []
        if isinstance(w, dict)
    }
    if full != captured:
        out.append(
            f"L5 copies: capture.yaml ci_workflows full {sorted(full)} disagrees with "
            f"captured claude_code_transcript rows {sorted(captured)}"
        )
    image = _load(root, _image_path())
    consumers = image.get("consumers") if isinstance(image, dict) else None
    for row in _rows(doc):
        host = row.get("persona_host")
        if host is not None and not (isinstance(consumers, dict) and host in consumers):
            out.append(f"L5 copies: {row.get('id')}: persona_host {host} is not a consumers key of {_image_path().as_posix()}")
    return out


def coverage_problems(root: Path, today: dt.date | None = None, files: list[str] | None = None) -> list[str]:
    """Every problem of the registry against the tree; files is the tracked non-test .py list when the caller holds it."""
    doc, problems = _registry(root)
    if doc is None:
        return problems
    today = today or dt.datetime.now(dt.UTC).date()
    files = _py_files(root) if files is None else files
    return (
        _shape_problems(root, doc, today)
        + _anchor_problems(root, doc)
        + _module_problems(root, doc, files)
        + _withheld_problems(root, doc, files)
        + _copy_problems(root, doc)
    )


def review_by_problems(root: Path, today: dt.date) -> list[str]:
    doc, problems = _registry(root)
    if doc is None:
        return problems
    out: list[str] = []
    for row in _rows(doc):
        cap = _capture(row)
        date = _parse_date(cap.get("review_by"))
        if cap.get("state") == "pending" and date is not None and date < today:
            out.append(
                f"{row.get('id')}: review_by {date} has passed; capture the surface, or move review_by later only under "
                "Decision 235's human gate (Decision 306), with a dated reason comment on the row"
            )
    return out


def _pending_count(root: Path) -> int:
    doc, _ = _registry(root)
    return 0 if doc is None else sum(1 for r in _rows(doc) if _capture(r).get("state") == "pending")


@registry.register("validate_capture_coverage", owner="platform")
def validate_capture_coverage(failed: list[str]) -> None:
    """config/agents.yaml covers every model-calling workflow step and transport importer; withheld only on exempt rows.

    Declares examined(workflow files plus Python files read, unit="capture_files") (Decision 170).
    """
    print("\n=== agent surface registry coverage ===")
    root = _common.ROOT
    files = _py_files(root)
    registry.examined(_flagged_jobs(root)[1] + len(files), unit="capture_files")
    problems = coverage_problems(root, files=files)
    for problem in problems:
        print(f"  FAIL: {problem}")
        failed.append(f"capture coverage: {problem}")
    if not problems:
        print("  PASS: every agent surface is on exactly one config/agents.yaml row")


@registry.register("validate_capture_review_by", owner="platform")
def validate_capture_review_by(failed: list[str]) -> None:
    """A pending row of config/agents.yaml past its review_by fails (full tier only).

    Declares examined(pending rows read, unit="pending_rows") (Decision 170).
    """
    print("\n=== agent surface review-by dates ===")
    root = _common.ROOT
    registry.examined(_pending_count(root), unit="pending_rows")
    problems = review_by_problems(root, dt.datetime.now(dt.UTC).date())
    for problem in problems:
        print(f"  FAIL: {problem}")
        failed.append(f"capture review_by: {problem}")
    if not problems:
        print("  PASS: no pending agent surface is past its review_by")
