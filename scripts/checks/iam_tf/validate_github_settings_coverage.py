"""GitHub settings coverage check and lookup (rec-6427, Decision 301 cl.3-4, Decision 248 cl.3).

config/change_surface/github/settings_coverage.yaml lists who sets each GitHub setting the repository depends on:
managed (a terraform/github address), by_hand (reason, UI path and proving check) or not_used. This check keeps it
honest offline (stdlib plus yaml, no provider download): every declared resource and ignore_changes attribute is
listed, every managed address exists in the HCL, and each row has exactly the keys its state allows.

  --lookup <text>   print each matching row; a managed row also prints how a change applies, derived by resource type
                    from scripts/ci/terraform_github_apply_gate.py's constants read by AST (never stored in the list)
  --survey [file]   compare the list with the provider version terraform/github locks, whose schema it dumps from that
                    root's installed provider, or with a recorded `terraform providers schema -json` dump; the
                    terraform-validate job runs it without a file (scripts/checks/_terraform.py, rec-6570)
"""

from __future__ import annotations

import ast
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry

LIST_PATH = "config/change_surface/github/settings_coverage.yaml"
TF_DIR = "terraform/github"
LOCK_PATH = f"{TF_DIR}/.terraform.lock.hcl"
GATE_PATH = "scripts/ci/terraform_github_apply_gate.py"
PROJECT_CONFIG_PATH = "docs/contracts/project-configuration.yaml"

STATES = ("managed", "by_hand", "not_used")
SCOPES = ("repository", "organization", "app", "account")
REASON_CLASSES = ("provider_gap", "secret_value", "operator_choice", "pending_move", "not_a_setting")
_COMMON_KEYS = {"id", "scope", "setting", "state"}
_KEYS = {
    "managed": _COMMON_KEYS | {"address"},
    "by_hand": _COMMON_KEYS | {"reason_class", "reason", "ui_path", "verify", "rec", "ref"},
    "not_used": set(_COMMON_KEYS),
}
_REQUIRED = {
    "managed": {"address"},
    "by_hand": {"reason_class", "reason", "ui_path", "verify"},
    "not_used": set(),
}
_PROVIDER_RE = re.compile(
    r'provider\s+"registry\.terraform\.io/integrations/github"\s*\{[^}]*?\bversion\s*=\s*"([^"]+)"', re.DOTALL
)
_RESOURCE_RE = re.compile(r'^[ \t]*resource\s+"([^"]+)"\s+"([^"]+)"\s*\{', re.MULTILINE)
_OTHER_BLOCK_RE = re.compile(r'^[ \t]*(module|data)\s+"([^"]+)"', re.MULTILINE)
_COUNT_RE = re.compile(r"^[ \t]*(count|for_each)\s*=", re.MULTILINE)
_IGNORE_RE = re.compile(r"\bignore_changes\s*=\s*")
_KEY_RE = re.compile(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*(?:=|\{)", re.MULTILINE)
_BARE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_REC_RE = re.compile(r"^rec-\d+$")
_TYPE_RE = re.compile(r"^github_[a-z0-9_]+$")


def _strip_comments(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif c == "#" or text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 1
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _block_end(text: str, open_pos: int) -> int:
    depth = 0
    in_str = False
    i = open_pos
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _top_level(body: str) -> str:
    """The body with every nested block's content dropped, so only its own keys remain."""
    out: list[str] = []
    depth = 0
    for c in body:
        if c == "{":
            depth += 1
            out.append(c if depth == 1 else "")
        elif c == "}":
            depth -= 1
            out.append(c if depth == 0 else "")
        elif depth == 0 or c == "\n":
            out.append(c)
    return "".join(out)


def _ignored(body: str, address: str, findings: list[str]) -> set[str]:
    attrs: set[str] = set()
    for match in _IGNORE_RE.finditer(body):
        rest = body[match.end() :]
        if not rest.startswith("["):
            token = rest.split("\n", 1)[0].strip()
            findings.append(f"{address}: ignore_changes is not a bare attribute list ({token!r})")
            continue
        end = rest.find("]")
        for item in re.split(r"[,\s]+", rest[1:end] if end >= 0 else rest[1:]):
            if not item:
                continue
            if _BARE_RE.match(item):
                attrs.add(item)
            else:
                findings.append(f"{address}: ignore_changes entry {item!r} is not a bare attribute name")
    return attrs


def declared(tf_texts: dict[str, str], findings: list[str]) -> dict[str, tuple[set[str], set[str]]]:
    """address -> (attributes and blocks set at the resource's top level, ignore_changes attributes)."""
    out: dict[str, tuple[set[str], set[str]]] = {}
    for name, raw in sorted(tf_texts.items()):
        text = _strip_comments(raw)
        for other in _OTHER_BLOCK_RE.finditer(text):
            findings.append(f"{name}: {other.group(1)} block {other.group(2)!r} is not covered by the list")
        for match in _RESOURCE_RE.finditer(text):
            address = f"{match.group(1)}.{match.group(2)}"
            body = text[match.end() : _block_end(text, match.end() - 1) - 1]
            if _COUNT_RE.search(body):
                findings.append(f"{address}: count or for_each makes its addresses unlistable")
            keys = set(_KEY_RE.findall(_top_level(body)))
            out[address] = (keys, _ignored(body, address, findings))
    return out


def _gate_constants(gate_text: str) -> dict[str, set[str]] | None:
    try:
        tree = ast.parse(gate_text)
    except SyntaxError:
        return None
    found: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                name = getattr(target, "id", "")
                if name in ("GATE_TYPES", "NON_GATE_TYPES", "RULESET"):
                    found[name] = {
                        c.value for c in ast.walk(node.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)
                    }
    return found if {"GATE_TYPES", "NON_GATE_TYPES", "RULESET"} <= set(found) else None


def apply_path(resource_type: str, constants: dict[str, set[str]] | None) -> str | None:
    if constants is None:
        return None
    if resource_type in constants["RULESET"]:
        return "operator admin tier (refused in CI)"
    if resource_type in constants["GATE_TYPES"]:
        return "CI apply once the operator names it in gate_change"
    if resource_type in constants["NON_GATE_TYPES"]:
        return "CI apply"
    return None


def _row_findings(rows: list[Any], config_ids: set[str] | None) -> list[str]:
    findings: list[str] = []
    seen: set[Any] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            findings.append(f"row {index}: not a mapping")
            continue
        rid = row.get("id")
        label = f"row {rid!r}"
        if not isinstance(rid, str) or not rid:
            findings.append(f"row {index}: id missing or not a string")
        elif rid in seen:
            findings.append(f"{label}: duplicate id")
        if isinstance(rid, str):
            seen.add(rid)
        state = row.get("state")
        if state not in STATES:
            findings.append(f"{label}: state {state!r} not one of {', '.join(STATES)}")
            continue
        if row.get("scope") not in SCOPES:
            findings.append(f"{label}: scope {row.get('scope')!r} not one of {', '.join(SCOPES)}")
        if not isinstance(row.get("setting"), str) or not row.get("setting"):
            findings.append(f"{label}: setting missing")
        for key in sorted(set(row) - _KEYS[state]):
            findings.append(f"{label}: key {key!r} is not allowed on a {state} row")
        for key in sorted(_REQUIRED[state] - set(row)):
            findings.append(f"{label}: {state} row lacks {key}")
        if state == "by_hand":
            findings += _by_hand_findings(label, row, config_ids)
    return findings


def _by_hand_findings(label: str, row: dict[str, Any], config_ids: set[str] | None) -> list[str]:
    findings: list[str] = []
    for key in ("reason", "ui_path", "verify"):
        if key in row and not (isinstance(row[key], str) and row[key].strip()):
            findings.append(f"{label}: {key} must be a non-empty string")
    reason_class = row.get("reason_class")
    if "reason_class" in row and reason_class not in REASON_CLASSES:
        findings.append(f"{label}: reason_class {reason_class!r} not one of {', '.join(REASON_CLASSES)}")
    if reason_class == "pending_move" and not (isinstance(row.get("rec"), str) and _REC_RE.match(row["rec"])):
        findings.append(f"{label}: pending_move names no rec id")
    if "ref" in row and config_ids is not None and row["ref"] not in config_ids:
        findings.append(f"{label}: ref {row['ref']!r} is not a {PROJECT_CONFIG_PATH} row id")
    return findings


def locked_version(lock_text: str) -> str | None:
    match = _PROVIDER_RE.search(lock_text)
    return match.group(1) if match else None


def coverage_findings(
    doc: Any,
    tf_texts: dict[str, str],
    lock_text: str | None,
    config_ids: set[str] | None,
) -> list[str]:
    if not isinstance(doc, dict) or not isinstance(doc.get("rows"), list):
        return [f"{LIST_PATH}: not a mapping with a rows list"]
    findings = _row_findings(doc["rows"], config_ids)
    rows = [r for r in doc["rows"] if isinstance(r, dict)]
    if lock_text is not None and locked_version(lock_text) is None:
        findings.append(f"{LOCK_PATH}: no integrations/github version")
    decl = declared(tf_texts, findings)
    managed = {r["address"]: r for r in rows if r.get("state") == "managed" and isinstance(r.get("address"), str)}
    for address in sorted(decl):
        if address not in managed:
            findings.append(f"{address}: declared under {TF_DIR} but has no managed row")
    by_hand = {r["setting"] for r in rows if r.get("state") == "by_hand" and isinstance(r.get("setting"), str)}
    for address, (_keys, ignored) in sorted(decl.items()):
        resource_type = address.split(".", 1)[0]
        for attr in sorted(ignored):
            if f"{resource_type}.{attr}" not in by_hand:
                findings.append(f"{address}: ignored attribute {attr} has no by_hand row")
    for managed_address, row in sorted(managed.items()):
        findings += _managed_findings(managed_address, row, decl)
    return findings


def _managed_findings(address: str, row: dict[str, Any], decl: dict[str, tuple[set[str], set[str]]]) -> list[str]:
    parts = address.split(".")
    base = ".".join(parts[:2])
    if base not in decl:
        return [f"row {row.get('id')!r}: managed address {address} is not declared under {TF_DIR}"]
    if len(parts) == 2:
        return []
    attr = parts[2]
    keys, ignored = decl[base]
    if attr not in keys:
        return [f"row {row.get('id')!r}: managed attribute {address} is not set in the HCL"]
    if attr in ignored:
        return [f"row {row.get('id')!r}: managed attribute {address} is in ignore_changes"]
    return []


def _load_yaml(path: Path, findings: list[str]) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        findings.append(f"{path.name}: unreadable ({type(exc).__name__})")
        return None


def _read(path: Path, findings: list[str]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        findings.append(f"{path.name}: unreadable ({type(exc).__name__})")
        return None


def _config_ids(root: Path, findings: list[str]) -> set[str] | None:
    data = _load_yaml(root / PROJECT_CONFIG_PATH, findings)
    settings = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(settings, list):
        findings.append(f"{PROJECT_CONFIG_PATH}: no settings list")
        return None
    return {r["id"] for r in settings if isinstance(r, dict) and isinstance(r.get("id"), str)}


def tree_findings(root: Path) -> tuple[list[str], int]:
    findings: list[str] = []
    list_path = root / LIST_PATH
    doc = _load_yaml(list_path, findings) if list_path.exists() else None
    if not list_path.exists():
        return [f"{LIST_PATH}: missing"], 0
    if doc is None and findings:
        return findings, 0
    tf_texts: dict[str, str] = {}
    for path in sorted((root / TF_DIR).glob("*.tf")):
        text = _read(path, findings)
        if text is not None:
            tf_texts[path.name] = text
    lock_text = _read(root / LOCK_PATH, findings)
    config_ids = _config_ids(root, findings)
    findings += coverage_findings(doc, tf_texts, lock_text, config_ids)
    return findings, len(doc.get("rows", [])) if isinstance(doc, dict) and isinstance(doc.get("rows"), list) else 0


@registry.register("validate_github_settings_coverage", owner="platform")
def validate_github_settings_coverage(failed: list[str]) -> None:
    """Every terraform/github address and ignore_changes attribute is listed, and every row is well formed."""
    print("\n=== GitHub settings coverage ===")
    findings, examined = tree_findings(_common.ROOT)
    for finding in findings:
        print(f"  - {finding}")
    if findings:
        failed.append("GitHub settings coverage")
    else:
        print(f"All {examined} row(s) of {LIST_PATH} are consistent with {TF_DIR}.")
    registry.examined(examined, unit="rows")


def lookup(root: Path, text: str) -> list[str]:
    findings: list[str] = []
    doc = _load_yaml(root / LIST_PATH, findings)
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return [f"{LIST_PATH}: not a mapping with a rows list"]
    gate = _read(root / GATE_PATH, findings)
    constants = _gate_constants(gate) if gate is not None else None
    needle = text.lower()
    lines: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        hay = " ".join(str(row.get(k, "")) for k in ("id", "setting", "address")).lower()
        if needle not in hay:
            continue
        lines.append(f"{row.get('id')}: state={row.get('state')} setting={row.get('setting')}")
        if row.get("state") == "managed":
            lines.append(f"  address: {row.get('address')}")
            path = apply_path(str(row.get("address", "")).split(".", 1)[0], constants)
            if path:
                lines.append(f"  applies: {path}")
        elif row.get("state") == "by_hand":
            lines.append(f"  reason: {row.get('reason')}")
            lines.append(f"  ui_path: {row.get('ui_path')}")
            lines.append(f"  verify: {row.get('verify')}")
    return [f"- {f}" for f in findings] + (lines or [f"no row matches {text!r}"])


def _options(block: dict[str, Any], prefix: str = "") -> set[str]:
    """Every settable option path of a schema block; a nested block adds its own path and its options'."""
    found = {f"{prefix}{n}" for n, a in block.get("attributes", {}).items() if a.get("optional") or a.get("required")}
    for name, nested in block.get("block_types", {}).items():
        found |= {f"{prefix}{name}"} | _options(nested.get("block", {}), f"{prefix}{name}.")
    return found


def locked_schema(root: Path, version: str | None) -> str:
    """The schema dump of the provider version terraform/github locks; exits with the command's output when terraform fails.

    `terraform providers schema` refuses a root whose S3 backend is not initialised, so it runs in a throwaway root
    pinned to the locked version and installed offline from the providers terraform/github's own init fetched.
    """
    provider = {"source": "integrations/github", "version": version}
    plugins = f"-plugin-dir={root / TF_DIR / '.terraform' / 'providers'}"
    with tempfile.TemporaryDirectory() as tmp:
        config = {"terraform": {"required_providers": {"github": provider}}}
        (Path(tmp) / "main.tf.json").write_text(json.dumps(config), encoding="utf-8")
        for args in (["init", "-input=false", "-no-color", plugins], ["providers", "schema", "-json"]):
            cmd = ["terraform", f"-chdir={tmp}", *args]
            result = _common.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=root)
            if result.returncode != 0:
                raise SystemExit(
                    f"terraform {args[0]} failed for integrations/github {version}:\n{result.stdout}{result.stderr}"
                )
    return result.stdout


def survey(root: Path, dump: str) -> tuple[list[str], list[str]]:
    """(missing, unknown) rows and options against a provider schema dump."""
    schema = json.loads(dump)
    provider = next(iter(schema["provider_schemas"].values()))["resource_schemas"]
    repo_types = {
        name
        for name, spec in provider.items()
        if name == "github_repository"
        or {"repository", "repository_id", "repositories"} & set(spec["block"].get("attributes", {}))
    }
    doc = yaml.safe_load((root / LIST_PATH).read_text(encoding="utf-8"))
    settings = {r["setting"] for r in doc["rows"] if r.get("scope") == "repository"}
    listed_types = {s for s in settings if _TYPE_RE.match(s)}
    managed_types = {r["address"].split(".", 1)[0] for r in doc["rows"] if r.get("state") == "managed"}
    ruleset_keys = {s.split(".", 1)[1] for s in settings if s.startswith("github_repository_ruleset.")}
    missing = [f"type {t}" for t in sorted(repo_types - listed_types)]
    unknown = [f"type {t}" for t in sorted(listed_types - set(provider))]
    known = {t: set(options) for t, options in (doc.get("known_options") or {}).items()}
    known.setdefault("github_repository", set()).update(
        s.split(".", 1)[1] for s in settings if s.startswith("github_repository.")
    )
    for name in sorted((set(known) | managed_types) & set(provider)):
        options = _options(provider[name]["block"])
        missing += [f"{name}.{o}" for o in sorted(options - known.get(name, set()))]
        unknown += [f"{name}.{o}" for o in sorted(known.get(name, set()) - options)]
    modelled = json.dumps(provider["github_repository_ruleset"]["block"])
    unknown += [f"github_repository_ruleset.{k}" for k in sorted(ruleset_keys) if f'"{k}"' in modelled]
    return missing, unknown


def survey_findings(root: Path, dump: str) -> list[str]:
    """What the provider version manages differently from the list, and what to do about it; empty when they agree."""
    missing, unknown = survey(root, dump)
    if not missing and not unknown:
        return []
    doc = yaml.safe_load((root / LIST_PATH).read_text(encoding="utf-8"))
    waiting = ", ".join(r["id"] for r in doc["rows"] if r.get("reason_class") in ("provider_gap", "pending_move"))
    return [
        *(f"new in this provider version: {m}" for m in missing),
        *(f"no longer as {LIST_PATH} records it: {u}" for u in unknown),
        f"Record each in {LIST_PATH} on the branch that moves the lock.",
        "A type or a github_repository option is a row; any other option goes under known_options.",
        f"Then file a rec for each hand-set setting that can now move to Terraform; these wait on the provider: {waiting}.",
    ]


def main(argv: list[str], root: Path | None = None) -> int:
    base = root if root is not None else _common.ROOT
    if len(argv) == 2 and argv[0] == "--lookup":
        print("\n".join(lookup(base, argv[1])))
        return 0
    if argv and argv[0] == "--survey" and len(argv) <= 2:
        version = locked_version((base / LOCK_PATH).read_text(encoding="utf-8"))
        dump = Path(argv[1]).read_text(encoding="utf-8") if argv[1:] else locked_schema(base, version)
        lines = survey_findings(base, dump)
        subject = argv[1] if argv[1:] else f"integrations/github {version}"
        print("\n".join(f"- {line}" for line in lines) or f"{subject} matches {LIST_PATH}.")
        return 1 if lines else 0
    if argv:
        print("usage: [--lookup <text> | --survey [file]]", file=sys.stderr)
        return 2
    findings, _ = tree_findings(base)
    print("\n".join(f"- {f}" for f in findings) or "ok")
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
