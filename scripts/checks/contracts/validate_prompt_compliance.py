"""Each rule in a skill's Behavioural Invariants block names something that enforces it."""

from __future__ import annotations

import json
import re
from pathlib import Path

from scripts.checks import _common, registry
from scripts.checks.contracts._shared import _load_prompt_compliance

_HOOK = re.compile(r"\.claude/hooks/[\w-]+\.(?:py|sh)")


def _wired_hooks(root: Path) -> set[str]:
    """Hook scripts that .claude/settings.json runs and that exist; empty when there is no settings file."""
    settings = root / ".claude" / "settings.json"
    if not settings.is_file():
        return set()
    hooks = json.dumps(json.loads(settings.read_text(encoding="utf-8")).get("hooks", {}))
    return {path for path in _HOOK.findall(hooks) if (root / path).is_file()}


@registry.register("validate_prompt_compliance", owner="platform")
def validate_prompt_compliance(failed: list[str]) -> None:
    """Fail a declared rule whose value is not a registered check or a wired hook (rec-4597; Decision 181 cl.2).

    It proves the named enforcer exists, not that the enforcer judges that rule. Declares examined(rules read)
    (Decision 170).
    """
    print("\n=== Prompt compliance check ===")
    compliance = _load_prompt_compliance()
    if compliance is None:
        print("prompt_compliance.py not found -- skipping.")
        registry.skipped("the prompt compliance module is not present")
        return

    root = _common.ROOT
    enforcers = set(registry._ALL_ENTRIES) | _wired_hooks(root)
    files = sorted({path for glob in compliance.get_behavioural_invariant_sources() for path in root.glob(glob)})
    problems: list[str] = []
    examined = 0
    for path in files:
        if not compliance.has_invariants_block(path):
            continue
        rel = path.relative_to(root).as_posix()
        rules = compliance.parse_invariants(path)
        if not rules:
            problems.append(f"{rel}: the Behavioural Invariants block holds no readable rule")
        examined += len(rules)
        problems += [
            f"{rel}: {rule}: {value!r} is neither a registered check nor a hook .claude/settings.json runs"
            for rule, value in rules.items()
            if str(value) not in enforcers
        ]
    registry.examined(examined, unit="declared_rules")
    if problems:
        print("Prompt compliance violations:")
        for problem in problems:
            print(f"  - {problem}")
        failed.append("Prompt compliance check")
    else:
        print(f"Prompt compliance: {examined} declared rule(s) in {len(files)} file(s), each names an enforcer that exists.")
