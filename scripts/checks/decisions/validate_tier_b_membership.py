"""The committed list of decisions a release ships matches its sources, and no shipping check newly stays undeclared."""

from __future__ import annotations

import yaml

from scripts.checks import _common, registry
from scripts.checks.decisions import tier_b_membership as membership

_LABEL = "Tier B membership"
FIX_THE_SOURCE = "restore or repair that file"


def _base_undeclared(base_text: str | None) -> tuple[frozenset[str] | None, str]:
    """The base list's undeclared checks, or None and why it cannot be compared."""
    text = base_text
    if text is None:
        base = _common.status_diff_base()
        if base is None:
            return None, "no diff base"
        shown = _common.run(
            ["git", "show", f"{base}:{membership.LIST_REL}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=_common.ROOT,
        )
        if shown.returncode != 0:
            return None, "list absent at base"
        text = shown.stdout
    try:
        rows = yaml.safe_load(text)["undeclared"]
        return frozenset(str(r) for r in rows), ""
    except (yaml.YAMLError, KeyError, TypeError):
        return None, "base list does not parse"


@registry.register("validate_tier_b_membership", owner="platform")
def validate_tier_b_membership(failed: list[str], base_text: str | None = None) -> None:
    print("\n=== Decisions a release ships ===")
    try:
        document, problems = membership.current()
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        detail = f"a source cannot be read ({type(exc).__name__}: {exc})"
        registry.skipped(detail)
        failed.append(f"{_LABEL}: {detail}; {FIX_THE_SOURCE}")
        return
    target = _common.ROOT / membership.LIST_REL
    committed = target.read_text(encoding="utf-8") if target.exists() else None
    if not problems and committed != membership.render(document):
        problems.append(f"{membership.LIST_REL} is stale: run {membership.REGENERATE}")
    before, why = _base_undeclared(base_text)
    if before is None:
        print(f"  NOTE: undeclared comparison skipped ({why})")
    else:
        for name in sorted(set(document["undeclared"]) - before):
            problems.append(f"{name} ships but does not declare what it enforces: add @enforces(..., why=...)")
    registry.examined(len(document["decisions"]) + len(document["undeclared"]), unit="decisions and undeclared checks")
    failed.extend(f"{_LABEL}: {problem}" for problem in problems)
    if not problems:
        print(f"  PASS: {len(document['decisions'])} decisions, {len(document['undeclared'])} checks undeclared")
