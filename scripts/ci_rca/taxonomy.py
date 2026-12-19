"""Taxonomy loader and failure classifier for CI-RCA evidence bundles.

Loads the shipped part (config/ci_rca/taxonomy.yaml) and the instance part (ontheloop/ci_rca/taxonomy.yaml)
and classifies CI failures by function name (primary)
and log-pattern regex (fallback). Also resolves workflow names to tier values and
enumerates workflow names from .github/workflows/*.yml.

Used by: scripts/ci_rca/evidence, scripts/validate.py (validate_ci_rca_taxonomy).
"""

import json
import logging
import re
from pathlib import Path

from scripts.paths import role, role_rel

logger = logging.getLogger(__name__)

ROOT = Path(__file__).parent.parent.parent


def taxonomy_path() -> Path:
    return role("ci_rca_taxonomy")


def instance_taxonomy_path() -> Path:
    return ROOT / role_rel("ci_rca_taxonomy_instance")


_TAXONOMY_CACHE: dict | None = None
_MAP_KEYS = ("function_to_category", "step_name_to_category", "workflows")


def _read_part(p: Path) -> dict:
    import yaml

    if not p.exists():
        raise FileNotFoundError(f"Taxonomy file not found: {p}")
    try:
        with p.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ValueError(f"Malformed taxonomy YAML at {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Taxonomy at {p} must be a mapping, got {type(data).__name__}")
    return data


def load_parts(path: Path | None = None, *, instance_path: Path | None = None) -> tuple[dict, dict]:
    """Return the raw (shipped, instance) parts. A missing instance part reads as empty (adopter path)."""
    shipped = _read_part(Path(path) if path is not None else taxonomy_path())
    inst_p = Path(instance_path) if instance_path is not None else instance_taxonomy_path()
    instance = _read_part(inst_p) if inst_p.exists() else {}
    return shipped, instance


def combine(shipped: dict, instance: dict) -> dict:
    """Merge the instance part into the shipped part (extend-only); ValueError on a foreign key or a duplicate map key."""
    extra = sorted(set(instance) - set(_MAP_KEYS))
    if extra:
        raise ValueError(f"Instance taxonomy part holds keys outside {list(_MAP_KEYS)}: {extra}")
    combined = dict(shipped)
    for key in _MAP_KEYS:
        mine = instance.get(key) or {}
        theirs = shipped.get(key) or {}
        if not isinstance(mine, dict) or not isinstance(theirs, dict):
            raise ValueError(f"Taxonomy key {key!r} must be a mapping in both parts")
        dup = sorted(set(mine) & set(theirs))
        if dup:
            raise ValueError(f"Taxonomy key {key!r} holds {dup} in both parts")
        combined[key] = {**theirs, **mine}
    return combined


def load_taxonomy(path: Path | None = None, *, instance_path: Path | None = None) -> dict:
    """Load the taxonomy as one combined view. Raises FileNotFoundError or ValueError on failure.

    No argument: the shipped part (role ci_rca_taxonomy) plus the instance part (role ci_rca_taxonomy_instance).
    path alone: that one complete file, no merge. path and instance_path: those two parts.
    Defers all validation to explicit call (no raise at import time).
    """
    if path is not None and instance_path is None:
        data = _read_part(Path(path))
    else:
        shipped, instance = load_parts(path, instance_path=instance_path)
        data = combine(shipped, instance)
        data.setdefault("workflows", {})
        data.setdefault("step_name_to_category", {})
    required = {"function_to_category", "log_pattern_to_category", "workflows"}
    missing = required - data.keys()
    if missing:
        raise ValueError(f"Taxonomy missing required keys: {sorted(missing)}")
    return data


def _cached_taxonomy(path: Path | None = None) -> dict:
    global _TAXONOMY_CACHE
    if _TAXONOMY_CACHE is None or path is not None:
        _TAXONOMY_CACHE = load_taxonomy(path)
    return _TAXONOMY_CACHE


_FAILED_CHECKS_HEADER = "Failed checks:"


def _parse_failed_checks_block(log_text: str) -> list[str]:
    """Parse the named check(s) out of validate.py's authoritative "Failed checks:" summary
    block (see scripts/validate.py's `Failed checks:\\n  - <name>` emission). Returns the
    checks in the order they appear; an empty list if no such block is present.

    The retired executor's run summary parsed the same block until its deletion (rec-5868).
    """
    checks: list[str] = []
    in_block = False
    for raw_line in log_text.splitlines():
        stripped = raw_line.strip()
        if stripped == _FAILED_CHECKS_HEADER:
            in_block = True
            continue
        if not in_block:
            continue
        if stripped.startswith("- "):
            checks.append(stripped[2:].strip())
            continue
        if checks and (not stripped or stripped.startswith(("Fix all failures", "==="))):
            break
    return checks


def _classify_via_failed_checks_block(log_text: str, func_map: dict[str, str]) -> tuple[str, str, str] | None:
    """Priority-3 helper: resolve the first "Failed checks:" block entry that maps through
    function_to_category. Returns None if the block is absent or none of its entries map."""
    matches = _classify_all_via_failed_checks_block(log_text, func_map)
    return matches[0] if matches else None


def _classify_all_via_failed_checks_block(log_text: str, func_map: dict[str, str]) -> list[tuple[str, str, str]]:
    """Enumeration counterpart of `_classify_via_failed_checks_block`: every "Failed checks:"
    block entry that maps through function_to_category, deduplicated, in block order."""
    results: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for check_name in _parse_failed_checks_block(log_text):
        if check_name not in seen and check_name in func_map:
            results.append((func_map[check_name], check_name, "validate_failed_checks_block"))
            seen.add(check_name)
    return results


def _load_attributions(validation_result_path: Path | None) -> list[tuple[str, str]]:
    """Best-effort load of (check, label) pairs from a validation-result artifact's
    failed_check_attributions (schema_version 2, scripts.checks.validation_result). Never
    raises -- a missing, malformed, or absent artifact degrades to an empty list, which simply
    means Priority 0 does not fire (the caller falls through to the existing ladder)."""
    if validation_result_path is None:
        return []
    try:
        data = json.loads(Path(validation_result_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    raw = data.get("failed_check_attributions")
    if not isinstance(raw, list):
        return []
    pairs: list[tuple[str, str]] = []
    for entry in raw:
        if isinstance(entry, dict) and isinstance(entry.get("check"), str) and isinstance(entry.get("label"), str):
            pairs.append((entry["check"], entry["label"]))
    return pairs


def _load_check_details(validation_result_path: Path | None) -> dict[str, list[str]]:
    """Best-effort load of the top-level failed_check_details map (schema_version 3,
    scripts.checks.validation_result, this plan's coverage-failure-attribution channel) --
    {check: [detail, ...]}. Never raises -- a missing, malformed, or absent artifact (or one
    predating this field) degrades to an empty dict, which simply means no check declared detail
    this run; mirrors _load_attributions' degrade-gracefully contract. classify_failures' own
    return-tuple width is untouched -- detail travels on this separate channel, consumed only by
    scripts.ci_rca.evidence's _resolve_error_signatures."""
    if validation_result_path is None:
        return {}
    try:
        data = json.loads(Path(validation_result_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    raw = data.get("failed_check_details")
    if not isinstance(raw, dict):
        return {}
    result: dict[str, list[str]] = {}
    for check, detail in raw.items():
        if isinstance(check, str) and isinstance(detail, list) and all(isinstance(item, str) for item in detail):
            result[check] = list(detail)
    return result


def _classify_via_attribution(validation_result_path: Path | None, func_map: dict[str, str]) -> list[tuple[str, str, str]]:
    """Priority-0 helper: every validation-result attribution whose check name resolves through
    function_to_category -- the CARRIED fact (validate.py's own dispatch chokepoint attributed
    this label to this check), enumerated in first-seen order, deduplicated by check name. N
    attributions enumerate to N failures (T1.13 c11(ii))."""
    results: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for check, _label in _load_attributions(validation_result_path):
        if check not in seen and check in func_map:
            results.append((func_map[check], check, "validate_failed_check_attribution"))
            seen.add(check)
    return results


def _classify_via_jobs_step_name(
    jobs: list[dict] | None, step_map: dict[str, str], func_map: dict[str, str]
) -> tuple[str, str, str] | None:
    """Priority 1+2 helper for classify_failure (singular): the first failed jobs-JSON step name
    matching step_name_to_category, else the first matching function_to_category. Factored out
    so classify_failure's own branch count (Decision 43) absorbs one Call node instead of two
    nested loops."""
    if not jobs:
        return None
    for job in jobs:
        for step in job.get("steps", []):
            if step.get("conclusion") == "failure":
                step_name = step.get("name", "")
                if step_name in step_map:
                    return (step_map[step_name], step_name, "step_name_to_category")
    for job in jobs:
        for step in job.get("steps", []):
            if step.get("conclusion") == "failure":
                step_name = step.get("name", "")
                if step_name in func_map:
                    return (func_map[step_name], step_name, "function_to_category")
    return None


def classify_failure(
    log_text: str,
    jobs: list[dict] | None = None,
    path: Path | None = None,
    validation_result_path: Path | None = None,
    *,
    complete: bool = True,
    has_junit_cause_group: bool = False,
) -> tuple[str, str, str]:
    """Classify a CI failure. Returns (failure_category, failed_check, classification_source).

    Priority: (0) function_to_category on a validation-result artifact's own
                  failed_check_attributions (the CARRIED fact -- outranks every derived signal
                  below, including Priority 1's step-name match),
              (1) step_name_to_category on failed steps from jobs JSON,
              (2) function_to_category on failed step names from jobs JSON,
              (3) function_to_category on the authoritative "Failed checks:" summary block
                  (validate.py's own list of checks that actually FAILED),
              refusal: when evidence is incomplete (`complete=False`) AND no Priority 0-3 source
                  matched AND no junit cause-group is available (`has_junit_cause_group=False`),
                  return ("evidence_insufficient", ...) instead of guessing via Priority 4/5 --
                  the rec-2958 false-positive mode (a passing check's name merely APPEARING in a
                  truncated log). Stands down when a junit cause-group exists (Decision 142:
                  never override an available cause-anchored group).
              (4) function_to_category on log text (whole-log substring scan),
              (5) log_pattern_to_category regex fallback,
              (6) taxonomy_fallback (unknown).
    """
    taxonomy = _cached_taxonomy(path)
    func_map: dict[str, str] = taxonomy.get("function_to_category") or {}
    step_map: dict[str, str] = taxonomy.get("step_name_to_category") or {}
    pattern_list: list[dict] = taxonomy.get("log_pattern_to_category") or []

    # Priority 0: validation-result attribution artifact -> function_to_category.
    attributed = _classify_via_attribution(validation_result_path, func_map)
    if attributed:
        return attributed[0]

    # Priority 1+2: jobs JSON failed step name -> step_name_to_category, else function_to_category.
    jobs_result = _classify_via_jobs_step_name(jobs, step_map, func_map)
    if jobs_result is not None:
        return jobs_result

    # Priority 3: authoritative "Failed checks:" summary block -> function_to_category. Takes
    # priority over the whole-log substring scan below so a validate.py aggregate failure is
    # categorized by the check that actually FAILED, not by an arbitrary first-substring-hit
    # against a validate_* name that merely appears in a passing check's output.
    block_result = _classify_via_failed_checks_block(log_text, func_map)
    if block_result is not None:
        return block_result

    # Refusal: preempts Priority 4/5's guesses when evidence is incomplete, no attribution
    # artifact matched, and no junit cause-group is available (see docstring).
    if not complete and not has_junit_cause_group:
        return ("evidence_insufficient", "evidence_insufficient", "evidence_insufficient_refusal")

    # Priority 4: function_to_category substring scan on log text
    for func_name, category in func_map.items():
        if func_name in log_text:
            return (category, func_name, "function_to_category")

    # Priority 5: log pattern regex fallback
    for entry in pattern_list:
        pat = entry.get("pattern", "")
        category = entry.get("category", "unknown")
        check_name = entry.get("check_name", "unknown")
        try:
            if re.search(pat, log_text, re.MULTILINE):
                return (category, check_name, "log_pattern_to_category")
        except re.error:
            logger.warning("Invalid taxonomy regex: %r", pat)

    return ("unknown", "unknown", "taxonomy_fallback")


def classify_failures(
    log_text: str,
    jobs: list[dict] | None = None,
    path: Path | None = None,
    validation_result_path: Path | None = None,
    *,
    complete: bool = True,
    has_junit_cause_group: bool = False,
) -> list[tuple[str, str, str]]:
    """Enumerate all distinct failed checks. jobs-JSON step names take priority over log text.

    Genuinely-distinct failures are enumerated from THREE authoritative sources: (0) a
    validation-result artifact's own failed_check_attributions (N attributions enumerate to N
    failures -- T1.13 c11(ii); this is the PRODUCTION entry point, so Priority 0 must outrank
    Priority 1's jobs-JSON step-name match, which would otherwise win on a full-tier aggregate
    step name like 'Validate full tier (...)'), (1) jobs-JSON failed step names (each failed
    step is a real, independently-reported GitHub Actions failure), and (2) validate.py's own
    "Failed checks:" summary block (each named entry is a check validate.py itself determined
    FAILED). Enumeration never falls back to a whole-log function_to_category substring scan --
    do NOT enumerate every substring hit across the whole log. The fetched log is the FULL job
    log (gh run view --log-failed), which routinely mentions many unrelated validate_* function
    names from checks that ran and passed earlier in the same job; treating each substring hit
    as a distinct failure caused a spurious multi-category bundle fan-out that defeated the
    fingerprint dedup guard (2026-07 incident: one real failure fanned into 6 bundles, one of
    which was a novel fingerprint that tripped the then-all-or-nothing guard). When no
    authoritative source yields a match, fall back to a SINGLE classify_failure() call over the
    log text (which itself may still resolve via the "Failed checks:" block, the
    evidence_insufficient refusal, or the lower-priority substring/regex fallbacks).
    """
    taxonomy = _cached_taxonomy(path)
    func_map: dict[str, str] = taxonomy.get("function_to_category") or {}
    step_map: dict[str, str] = taxonomy.get("step_name_to_category") or {}

    # Priority 0: validation-result attribution artifact -> function_to_category.
    attributed = _classify_via_attribution(validation_result_path, func_map)
    if attributed:
        return attributed

    results: list[tuple[str, str, str]] = []
    seen_checks: set[str] = set()

    # Priority 1+2: jobs JSON failed step names -- the only reliable multi-failure enumeration.
    if jobs:
        for job in jobs:
            for step in job.get("steps", []):
                if step.get("conclusion") == "failure":
                    step_name = step.get("name", "")
                    if step_name not in seen_checks:
                        if step_name in step_map:
                            results.append((step_map[step_name], step_name, "step_name_to_category"))
                            seen_checks.add(step_name)
                        elif step_name in func_map:
                            results.append((func_map[step_name], step_name, "function_to_category"))
                            seen_checks.add(step_name)

    # Priority 3: authoritative "Failed checks:" summary block -- each named entry is a genuine,
    # independently-reported validate.py failure, so (unlike the banned whole-log substring
    # scan) enumerating every entry here does not reintroduce the fan-out bug.
    if not results:
        results.extend(_classify_all_via_failed_checks_block(log_text, func_map))

    # Fallback: no authoritative source classified anything -- single priority-ordered
    # classification over the log text (same logic classify_failure() already uses for the
    # singular case, including its evidence_insufficient refusal gate).
    if not results:
        results.append(
            classify_failure(
                log_text,
                jobs,
                path,
                validation_result_path,
                complete=complete,
                has_junit_cause_group=has_junit_cause_group,
            )
        )

    return results


_MISS = "__workflow_tier_miss__"


def resolve_workflow_tier_raw(workflow_name: str, path: Path | None = None) -> str:
    """Map a workflow name to its RAW tier string, never collapsing 'not_a_gate' or a taxonomy
    miss to 'unknown' -- the two are kept distinguishable so a caller (detection_gap.escape_mode's
    raw-tier rule) can tell "this workflow was never a gate" apart from "this workflow name is not
    in the taxonomy at all". A miss returns the internal _MISS sentinel, never 'unknown'.

    resolve_workflow_tier is a thin delegation wrapper over this function that restores the
    collapsed OBSERVABLE contract ('unknown' for both misses and not_a_gate); this is the one
    place that queries the taxonomy's `workflows` map, so the two never drift apart.
    """
    taxonomy = _cached_taxonomy(path)
    workflows_map: dict[str, dict] = taxonomy.get("workflows") or {}
    entry = workflows_map.get(workflow_name)
    if entry is None:
        logger.warning("workflows miss: %r not in taxonomy", workflow_name)
        return _MISS
    return entry["tier"]


def resolve_workflow_tier(workflow_name: str, path: Path | None = None) -> str:
    """Map a workflow name to its tier string. Returns 'unknown' for misses and 'not_a_gate' sentinels.

    Delegation wrapper over resolve_workflow_tier_raw: this function's OBSERVABLE return contract
    is unchanged by that split -- a miss and a not_a_gate tier both still collapse to 'unknown'.
    """
    raw = resolve_workflow_tier_raw(workflow_name, path)
    return "unknown" if raw in ("not_a_gate", _MISS) else raw


def enumerate_workflow_name_paths(workflows_dir: Path | None = None) -> list[tuple[str, Path]]:
    """Return sorted list of (name, path) pairs from .github/workflows/*.yml files.

    The single-source enumeration: the agent-loop cap census
    (scripts/checks/ci_guards/_agent_loop_caps.py) keys on FILE PATH while
    the taxonomy's workflow rows key on display NAME, so this is the one place that
    maps one to the other -- a second independent glob would be a second surface that could drift
    from this one. enumerate_workflow_names is now a name-only projection over this function and
    must stay bit-identical to it: same sorted(glob) order, same "append only when the parsed
    mapping has a name key" rule, same broad except/logger.warning on an unparseable file.
    """
    import yaml

    wdir = workflows_dir if workflows_dir is not None else (ROOT / ".github" / "workflows")
    pairs: list[tuple[str, Path]] = []
    for wf_path in sorted(Path(wdir).glob("*.yml")):
        try:
            with wf_path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict) and "name" in data:
                pairs.append((str(data["name"]), wf_path))
        except Exception:
            logger.warning("Could not extract name from %s", wf_path)
    return pairs


def enumerate_workflow_names(workflows_dir: Path | None = None) -> list[str]:
    """Return sorted list of 'name:' values from .github/workflows/*.yml files.

    Name-only projection over enumerate_workflow_name_paths -- see that function's docstring for
    the shared enumeration/skip rules this must stay behaviour-identical to.
    """
    return [name for name, _ in enumerate_workflow_name_paths(workflows_dir)]
