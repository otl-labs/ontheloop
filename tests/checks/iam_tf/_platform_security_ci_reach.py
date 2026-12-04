"""CI-reach helpers for the platform-security detector guard (moved whole from test_platform_role_iam_change_alarms.py).

A PutMetricData grant is judged by whole-statement canonical equality (rec-6000 Amendment 1): the only admitted shape is
one enumerated template whose single namespace is allowlisted and not a protected one (a namespace any terraform/bootstrap
resource declares). Anything else naming PutMetricData is a problem, whatever its effect or spelling.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from scripts.checks.iam_tf import _read_coverage as rc
from tests.checks.iam_tf._platform_security_hcl import _block_body, _resources, _strip_comments

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BOOTSTRAP_DIR = _REPO_ROOT / "terraform" / "bootstrap"
_PERSONAL_DIR = _REPO_ROOT / "terraform" / "personal"

_READ_VERB_PREFIXES = ("Get", "Describe", "List", "Lookup", "Filter", "Test")
_DETECTOR_TARGETS = (
    "arn:aws:logs:REGION:ACCT:log-group:platform-security-cloudtrail",
    "arn:aws:logs:REGION:ACCT:log-group:platform-security-cloudtrail:log-stream:ACCT_CloudTrail_REGION",
    "arn:aws:cloudwatch:REGION:ACCT:alarm:platform-security-iam-event-heartbeat",
    "arn:aws:cloudtrail:REGION:ACCT:trail/platform-security-trail",
    "arn:aws:s3:::platform-security-trail-ACCT-REGION",
    "arn:aws:s3:::platform-security-trail-ACCT-REGION/AWSLogs/ACCT/object",
    "arn:aws:iam::ACCT:role/platform-security-cloudtrail-logs",
    "arn:aws:iam::ACCT:policy/platform-security-detector-admin",
    "arn:aws:states:REGION:ACCT:stateMachine:platform-security-heartbeat-canary",
    "arn:aws:states:REGION:ACCT:execution:platform-security-heartbeat-canary:probe",
    "arn:aws:scheduler:REGION:ACCT:schedule/platform-security-heartbeat/platform-security-heartbeat-canary",
    "arn:aws:scheduler:REGION:ACCT:schedule-group/platform-security-heartbeat",
    "arn:aws:iam::ACCT:role/platform-security-heartbeat-canary",
    "arn:aws:iam::ACCT:role/platform-security-heartbeat-scheduler",
)
_ADMITTED_NAMESPACES = frozenset({"AgentPlatform/ConvergenceHealth"})
_PMD = re.compile(r"putmetricdata", re.IGNORECASE)
_NS_LITERAL = re.compile(r"\bnamespace\s*=\s*([^\n]*)")
_NS_QUOTED = re.compile(r'"([^"$\\]*)"\s*(?:#.*|//.*)?')
_TEMPLATE = re.compile(
    r'\s*(?:sid\s*=\s*"[A-Za-z0-9]+"\s*)?'
    r'actions\s*=\s*\["cloudwatch:PutMetricData"\],?\s*'
    r'resources\s*=\s*\["\*"\],?\s*'
    r'condition\s*\{\s*test\s*=\s*"StringEquals"\s*'
    r'variable\s*=\s*"cloudwatch:namespace"\s*'
    r'values\s*=\s*\["(?P<ns>[A-Za-z0-9_./-]+)"\],?\s*\}\s*'
)


def _policy_doc_statements(text: str) -> list[dict]:
    """statement { } blocks of every data aws_iam_policy_document in a file."""
    out: list[dict] = []
    for kind, rtype, rname in _resources(text):
        if kind != "data" or rtype != "aws_iam_policy_document":
            continue
        m = re.search(rf'data\s+"aws_iam_policy_document"\s+"{rname}"\s*\{{', text)
        body = _block_body(text, m.end() - 1) if m else ""
        for sm in re.finditer(r"\bstatement\s*\{", _strip_comments(body)):
            stmt = _block_body(body, sm.end() - 1)
            eff = re.search(r'effect\s*=\s*"(\w+)"', stmt)
            acts = re.search(r"\bactions\s*=\s*\[(.*?)\]", stmt, re.S)
            res = re.search(r"\bresources\s*=\s*\[(.*?)\]", stmt, re.S)
            out.append(
                {
                    "sid": rname,
                    "effect": eff.group(1) if eff else "Allow",
                    "actions": re.findall(r'"([^"]+)"', acts.group(1)) if acts else [],
                    "resources_raw": res.group(1) if res else "",
                    "body": stmt,
                }
            )
    return out


def _oidc_texts() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(_PERSONAL_DIR.glob("oidc*.tf"))}


def _bootstrap_texts() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(_BOOTSTRAP_DIR.glob("*.tf"))}


def ci_statements(oidc_texts: dict[str, str] | None = None) -> list[dict]:
    root = rc._read_root_text(_BOOTSTRAP_DIR)
    stmts = rc._parse_bootstrap_statements(root, "github_ci_apply") + rc._parse_managed_policy_statements(
        root, "github_ci_apply_reads"
    )
    for text in (oidc_texts if oidc_texts is not None else _oidc_texts()).values():
        stmts += _policy_doc_statements(text)
    return stmts


def protected_namespaces(texts: dict[str, str] | None = None) -> tuple[set[str], list[str]]:
    """Every namespace literal terraform/bootstrap/*.tf declares (raw text, comments included) and a problem per
    namespace assignment that is not exactly one quoted literal without interpolation."""
    found: set[str] = set()
    problems: list[str] = []
    for fname, text in (texts if texts is not None else _bootstrap_texts()).items():
        for m in _NS_LITERAL.finditer(text):
            quoted = _NS_QUOTED.fullmatch(m.group(1).strip())
            if quoted:
                found.add(quoted.group(1))
            else:
                problems.append(f"{fname}: namespace assignment is not one quoted literal ({m.group(0).strip()})")
    return found, problems


def _bearing(stmt: dict) -> bool:
    if _PMD.search(stmt.get("body") or ""):
        return True
    return any(str(a).casefold() == "cloudwatch:putmetricdata" for a in stmt.get("actions") or [])


def _admitted(stmt: dict, protected: set[str]) -> bool:
    body = stmt.get("body")
    m = _TEMPLATE.fullmatch(body) if isinstance(body, str) else None
    return m is not None and m.group("ns") in _ADMITTED_NAMESPACES and m.group("ns") not in protected


def _closure_problems(oidc_texts: dict[str, str], protected: set[str]) -> list[str]:
    problems: list[str] = []
    for fname, text in oidc_texts.items():
        stmts = _policy_doc_statements(text)
        admitted = [st for st in stmts if _bearing(st) and _admitted(st, protected)]
        inside = sum(len(_PMD.findall(st["body"])) for st in admitted)
        if len(_PMD.findall(text)) != inside:
            problems.append(f"{fname}: putmetricdata appears outside an admitted statement body")
        if admitted and "override_policy_documents" in text:
            problems.append(f"{fname}: override_policy_documents beside an admitted PutMetricData statement")
    return problems


def _mutating(action: str) -> bool:
    service, _, verb = action.partition(":")
    if action == "*":
        return True
    if service not in {"logs", "cloudwatch", "cloudtrail", "s3", "iam", "states", "scheduler"}:
        return False
    return not (verb.startswith(_READ_VERB_PREFIXES) or verb in {"StartQuery", "StopQuery"})


def ci_grant_problems(
    statements: list[dict],
    bootstrap_texts: dict[str, str] | None = None,
    oidc_texts: dict[str, str] | None = None,
) -> list[str]:
    protected, problems = protected_namespaces(bootstrap_texts)
    problems = list(problems)
    problems += _closure_problems(oidc_texts if oidc_texts is not None else _oidc_texts(), protected)
    for stmt in statements:
        if _bearing(stmt):
            if not _admitted(stmt, protected):
                problems.append(f"CI statement {stmt.get('sid')} names PutMetricData outside the admitted canonical shape")
            continue
        if (stmt.get("effect") or "Allow") != "Allow":
            continue
        writes = [a for a in stmt.get("actions") or [] if _mutating(a)]
        if not writes:
            continue
        for raw in re.findall(r'"([^"]+)"', stmt.get("resources_raw") or ""):
            concrete = raw.replace("${var.account_id}", "ACCT").replace("${var.aws_region}", "REGION")
            concrete = re.sub(r"\$\{[^}]*\}", "\x00", concrete)
            hit = [t for t in _DETECTOR_TARGETS if fnmatch.fnmatchcase(t, concrete)]
            if hit:
                problems.append(f"CI statement {stmt.get('sid')} grants {writes} on {raw} (reaches {hit[0]})")
    return problems
