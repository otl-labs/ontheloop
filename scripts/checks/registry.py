"""This repository's list of checks: ordered per tier (Decision 104, dispatch rewired to per-domain manifests by
Decision 169, amending Decision 104's facade re-export mechanism). The engine that registers, finds and accounts for a check
is ontheloop.checks (rec-6817); this module hands its names on and adds what only this repository has: the manifests, the
tier order, the owner metadata and the two fixed-point gates. No engine code is defined here
(tests/release/test_check_engine.py).

``register()`` tags a validate_*/check_* function with its owner metadata -- UNCHANGED, and still
the sole identity/ownership oracle (97 sites, orphan-detection AST walk target). Dispatch and
tier-sequence derivation now come from the 16 per-domain scripts/checks/<domain>/_manifest.py
``Entry`` manifests (grammar: docs/contracts/check-manifest.yaml), never from a facade re-export
block in scripts/validate.py.

Registering a new check touches SEVEN surfaces, not merely this package (retracts the earlier
"touches ONLY this package" claim -- three of the seven sit outside scripts/checks entirely; plan-
obligation-closure / docs/contracts/plan-obligations.yaml): (1) the check module under
scripts/checks/<domain>/; (2) its ``@register(...)`` decoration; (3) an ``Entry`` literal (bare
string-literal module=/attr=) in that domain's ``_manifest.py`` -- an Entry's tier fields
(``pre``, ``full_segment``, ``pre_globs``) are now a DIRECTION-GATED transition, not a frictionless
edit: demoting one (losing ``pre``, losing ``full_segment``, or narrowing ``pre_globs`` below its
prior coverage) requires a ``# tier-demotion-approved: dec-NNN <reason>`` marker, enforced by
``validate_tier_demotion_markers`` (scripts/checks/verification/validate_tier_demotion_markers.py,
Decision 187, audit finding LSA-01 leg a) against the git base ref, never a committed roster; (4) a
config/ci_rca_taxonomy.yaml ``function_to_category`` row; (5) a
the verification_registry role folder's entries/<check_id>.yaml shard per GRADUATED verification_plan
step (not per check); (6) the mirror test at tests/<mirrored>/test_<module>.py -- which must ALSO
exercise at least one FAILING path, enforced by ``validate_red_case_floor``
(scripts/checks/verification/validate_red_case_floor.py, audit finding LSA-03), which proves
red-case SHAPE (at least one assertion expects the check under test to fail), never EFFICACY (that
the fixture would genuinely catch a broken check) -- execution-grade proof of efficacy is an
unenforced residual owned by T3.7's scheduled alarm lane (CD.12); (7) an ``examined()``/
``skipped()`` declaration on every reachable exit path of the check body itself (Decision 170,
docs/contracts/check-accounting.yaml) -- the accounting channel, so the check's own run
evidence distinguishes a vacuous pass, a skip and an enforced pass instead of collapsing all
three into "not failed". scripts/validate.py itself is still never touched. scripts/CLAUDE.md
points at this enumeration; it does not restate it.

Accounting channel (Decision 170, ontheloop.checks). A registered check's body -- or a non-check scaffold wrapped
in ``outcome_scope`` -- declares what it examined via ``examined(count, unit=)`` or that it
skipped via ``skipped(reason)``. The declaration is held in a per-dispatch SLOT (module-level,
reset on each ``outcome_scope`` entry -- dispatch is sequential, never concurrent, so this is not
reentrant by design) and is harvested by the caller immediately after the scope exits via
``pop_declaration()``. ``derive_status()``/``build_outcome()`` are the SOLE place the five
outcome states (failed/skipped/vacuous/enforced/undeclared) are computed, so they can never drift
apart: an append to ``failed`` always yields "failed" regardless of what was declared; absent
that, a ``skipped(reason)`` declaration yields "skipped", an ``examined(0)`` declaration yields
"vacuous", an ``examined(n>0)`` declaration yields "enforced", and no declaration at all yields
"undeclared". The ROW ACCUMULATOR this feeds (one ``CheckOutcome`` per dispatched check/scaffold)
lives in ``scripts.checks.validation_result`` -- not here -- because it resets per RUN via that
module's own ``clear()``, mirroring the existing ``_ATTRIBUTIONS`` contract.

``resolve(name)`` imports the Entry's defining module and returns ``getattr(module, entry.attr)``
at CALL TIME. The module import may be cached (importlib's own sys.modules cache); the RESOLVED
CALLABLE is NEVER cached, so a test's ``patch("<defining module>.<attr>", ...)`` still intercepts
through a real dispatch pass. ``all_checks()`` imports every manifest-declared module (populating
the engine's table via each module's own ``@register`` decorator) before returning the registry -- the
ONLY place this package imports check modules; doing so at THIS module's own import time would be
a genuine circular import, since every check module does ``from scripts.checks import registry``.

Tier dispatch (scripts/validate.py) iterates ``pre_sequence()``/``full_sequence()``; each "check"
step is resolved via ``resolve(name)(failed)`` and each "scaffold" step is resolved against a dict
of closures built locally in main() (they close over per-run locals a generic registry cannot own).
"""

from __future__ import annotations

import dataclasses
import fnmatch
import sys
from collections.abc import Callable
from typing import Any

import ontheloop.checks as _engine
from ontheloop.checks import (
    STATUS_VOCABULARY,
    CheckOutcome,
    UnknownCheckError,
    build_outcome,
    derive_status,
    examined,
    failure_detail,
    outcome_scope,
    pop_declaration,
    pop_failure_detail,
    skipped,
)
from ontheloop.checks import Declaration as _Declaration  # noqa: F401 -- tests annotate with registry._Declaration
from scripts.checks import _common
from scripts.checks._schema import Entry
from scripts.checks.ci_guards._manifest import ENTRIES as _CI_GUARDS_ENTRIES
from scripts.checks.contracts._manifest import ENTRIES as _CONTRACTS_ENTRIES
from scripts.checks.decisions._manifest import ENTRIES as _DECISIONS_ENTRIES
from scripts.checks.deps._manifest import ENTRIES as _DEPS_ENTRIES
from scripts.checks.executor._manifest import ENTRIES as _EXECUTOR_ENTRIES
from scripts.checks.hygiene._manifest import ENTRIES as _HYGIENE_ENTRIES
from scripts.checks.iam_tf._manifest import ENTRIES as _IAM_TF_ENTRIES
from scripts.checks.lambda_pkg._manifest import ENTRIES as _LAMBDA_PKG_ENTRIES
from scripts.checks.misc._manifest import ENTRIES as _MISC_ENTRIES
from scripts.checks.ops_governance._manifest import ENTRIES as _OPS_GOVERNANCE_ENTRIES
from scripts.checks.prose._manifest import ENTRIES as _PROSE_ENTRIES
from scripts.checks.roadmap._manifest import ENTRIES as _ROADMAP_ENTRIES
from scripts.checks.sloc._manifest import ENTRIES as _SLOC_ENTRIES
from scripts.checks.structural._manifest import ENTRIES as _STRUCTURAL_ENTRIES
from scripts.checks.typing._manifest import ENTRIES as _TYPING_ENTRIES
from scripts.checks.verification._manifest import ENTRIES as _VERIFICATION_ENTRIES
from scripts.paths import PathRoleError, ProjectRootNotFound, role_rel

__all__ = [
    "STATUS_VOCABULARY",
    "AuditorClosureError",
    "BadRoleGlob",
    "Check",
    "CheckOutcome",
    "Entry",
    "Step",
    "UnknownCheckError",
    "WeakeningGateError",
    "all_checks",
    "build_outcome",
    "derive_status",
    "entry_globs",
    "examined",
    "expand",
    "expander",
    "failure_detail",
    "full_sequence",
    "get_check",
    "outcome_scope",
    "pop_declaration",
    "pop_failure_detail",
    "pre_sequence",
    "register",
    "resolve",
    "role_name",
    "skipped",
]

_VALID_OWNERS = ("platform",)


@dataclasses.dataclass(frozen=True)
class Check(_engine.Check):
    """The engine's Check plus this repository's ownership metadata.

    `owner` is consumer-facing metadata, not a dispatch input: pre_sequence()/full_sequence() dispatch by Step.name,
    so it never affects whether or when a check runs. Its sole reader today is
    tests/checks/registry/test_check_metadata.py::TestOwnerMetadata.
    """

    owner: str = "platform"
    product_coupled: bool = False

    def __post_init__(self) -> None:
        if self.owner not in _VALID_OWNERS:
            raise ValueError(f"Check {self.name!r}: owner must be one of {_VALID_OWNERS}, got {self.owner!r}")


def register[F: Callable[..., Any]](name: str, owner: str = "platform", product_coupled: bool = False) -> Callable[[F], F]:
    """Decorator registering a validate_*/check_* function under `name`.

    `name` is the manifest Entry.name / Entry.attr key and the AST-orphan-detection identity --
    normally identical to the decorated function's own __name__.
    """
    return _engine.record(Check(name=name, owner=owner, product_coupled=product_coupled))


_ALL_ENTRIES: dict[str, Entry] = {
    entry.name: entry
    for entry in (
        *_CI_GUARDS_ENTRIES,
        *_CONTRACTS_ENTRIES,
        *_DECISIONS_ENTRIES,
        *_DEPS_ENTRIES,
        *_EXECUTOR_ENTRIES,
        *_HYGIENE_ENTRIES,
        *_IAM_TF_ENTRIES,
        *_LAMBDA_PKG_ENTRIES,
        *_MISC_ENTRIES,
        *_OPS_GOVERNANCE_ENTRIES,
        *_PROSE_ENTRIES,
        *_ROADMAP_ENTRIES,
        *_SLOC_ENTRIES,
        *_STRUCTURAL_ENTRIES,
        *_TYPING_ENTRIES,
        *_VERIFICATION_ENTRIES,
    )
}


def resolve(name: str) -> Callable[..., None]:
    """The callable of check `name` in this repository's manifests, looked up afresh on every call. Callable[..., None]
    because a handful of checks accept additional keyword-only params beyond `failed` (e.g. validate_plan_documents'
    plans_dir/added_plan_names, used by non-dispatch-path test callers)."""
    return _engine.resolve(_ALL_ENTRIES, name)


def _owned(check: _engine.Check) -> Check:
    """A check that registers with the package itself has no owner field, so it gets this repository's defaults here.

    Such a check can name no other owner; a second owner would need a place to say so."""
    return check if isinstance(check, Check) else Check(check.name)


def get_check(name: str) -> Check:
    return _owned(_engine.get_check(name))


def all_checks() -> dict[str, Check]:
    """Import every manifest-declared module and return the complete roster as a MUTABLE dict (never a set -- see
    AGENTS.md constraint on ci-rca-taxonomy-covers-registry). The only place this package imports check modules -- see
    module docstring for why registry.py's own import time must not."""
    return {name: _owned(check) for name, check in _engine.load_checks(_ALL_ENTRIES.values()).items()}


@dataclasses.dataclass(frozen=True)
class Step:
    kind: str  # "check" | "scaffold"
    name: str
    pre_globs: tuple[str, ...] | None = None  # --pre only; None = ungated, always runs


def _c(name: str, pre_globs: tuple[str, ...] | None = None) -> Step:
    return Step(kind="check", name=name, pre_globs=pre_globs)


def _s(name: str) -> Step:
    return Step(kind="scaffold", name=name)


# --- Derived-sequence skeleton (Decision 169) -----------------------------------------------
#
# Cross-domain order is DERIVED, not hand-listed per check: each segment's domain-block order is
# pinned ONCE below as the domain's FIRST-APPEARANCE order in the pre-Decision-169 sequence
# (OD-0) -- a compact ordering key (one short tuple per segment), not a generated per-check
# roster. Within-domain order is whatever each domain's own scripts/checks/<domain>/_manifest.py
# ENTRIES tuple declares (OD-1/OD-2's cc_limits/sloc_limits/sloc_budget_raises ordering lives
# there). BYTE-PARITY of overall check order is NOT claimed or asserted -- only membership
# (Set identity) and the OD-0..OD-6 invariants (tests/checks/registry/test_sequences.py).

# The first fifteen entries keep their OD-0 first-appearance order verbatim. `executor`,
# `product` and `lambda_pkg` had ZERO pre membership until the full-only promotion wave, so they
# have no first-appearance position to preserve: they are APPENDED, in their relative
# full_after_lint order, which leaves every pre-existing domain block exactly where it was.
# An undeclared domain is not an error but a silent omission -- pre_sequence()'s
# `by_domain.get(domain, [])` walk only visits declared domains, so a promoted entry in an
# undeclared domain would never dispatch (pinned by tests/checks/registry/test_sequences.py).
_PRE_DOMAIN_ORDER: tuple[str, ...] = (
    "iam_tf",
    "hygiene",
    "ci_guards",
    "roadmap",
    "verification",
    "decisions",
    "sloc",
    "structural",
    "prose",
    "misc",
    "typing",
    "contracts",
    "ops_governance",
    "deps",
    "executor",
    "product",
    "lambda_pkg",
)

_FULL_SEGMENT_DOMAIN_ORDER: dict[str, tuple[str, ...]] = {
    "full_after_lint": (
        "hygiene",
        "ops_governance",
        "executor",
        "misc",
        "ci_guards",
        "sloc",
        "structural",
        "prose",
        "roadmap",
        "decisions",
        "lambda_pkg",
        "verification",
        "typing",
        "contracts",
        "iam_tf",
        "deps",
    ),
    "full_after_unit_tests": ("typing",),
    "full_after_terraform_checks": ("iam_tf",),
    "full_after_dependency_health": ("deps", "ci_guards", "contracts"),
    "full_after_ensure_fresh_dq": ("verification",),
}

# The six scaffold anchors (OD-3), in their frozen order, each paired with the full_segment token
# (docs/contracts/check-manifest.yaml) of the check block immediately following it -- None for the
# final anchor, which precedes no further checks.
_FULL_TIER_SKELETON: tuple[tuple[str, str | None], ...] = (
    # First because it reads live data with an AWS sign-in that lasts one hour.
    ("ensure_fresh_dq", "full_after_ensure_fresh_dq"),
    ("lint", "full_after_lint"),
    ("unit_tests", "full_after_unit_tests"),
    ("terraform_checks", "full_after_terraform_checks"),
    ("dependency_health", "full_after_dependency_health"),
    ("precommit_all_files", None),
)

_PRE_TIER_LEADING_SCAFFOLDS: tuple[str, ...] = ("lint", "precommit_changed", "mypy_diff", "pytest_diff")
_PRE_TIER_TRAILING_SCAFFOLDS: tuple[str, ...] = ("verifier_coverage_report", "budget_assertion")

# Names the MECHANISM (the check-fleet tier-demotion gate), never the protected set -- so this is
# not a roster. Closes the self-reference hole Decision 187's design named as its sharpest
# structural finding: without _assert_weakening_gate_intact below, the PR that demotes this gate
# out of its own sequence (or, in --pre, glob-gates it) is the PR under which the gate does not
# run. tests/checks/registry/test_sequences.py::TestWeakeningGateFixedPoint additionally pins
# this constant's VALUE by derivation (resolve(_WEAKENING_GATE) is the callable defined in the
# module that owns the tier-demotion-approved token), never by a literal comparison -- otherwise a
# PR could re-point this string at any other ungated pre entry and delete the gate's own Entry
# while every assertion below still passes.
_WEAKENING_GATE: str = "validate_tier_demotion_markers"


class WeakeningGateError(RuntimeError):
    """Raised by pre_sequence()/full_sequence() when the check-fleet tier-demotion gate
    (registry._WEAKENING_GATE) is absent from the derived sequence, or (--pre only) glob-gated."""


def _assert_weakening_gate_intact(steps: list[Step], *, pre_tier: bool) -> None:
    gate = next((step for step in steps if step.kind == "check" and step.name == _WEAKENING_GATE), None)
    if gate is None:
        raise WeakeningGateError(
            f"the check-fleet tier-demotion gate ({_WEAKENING_GATE!r}) is absent from this derived "
            "sequence -- the PR that demotes it out of the sequence would be the PR under which it "
            "stops running."
        )
    if pre_tier and gate.pre_globs is not None:
        raise WeakeningGateError(
            f"the check-fleet tier-demotion gate ({_WEAKENING_GATE!r}) is glob-gated in --pre "
            f"(pre_globs={gate.pre_globs!r}) -- a gated gate is one narrow-the-globs edit away from "
            "not running on the diff that demotes it; it must stay ungated."
        )


# Second fixed point (Decision 187 point 6 form, LSA-06): the pre-glob closure auditor
# (scripts/checks/deps/validate_pre_glob_closure.py) is now BLOCKING, so the same self-reference
# hole the tier-demotion gate closed above exists for its OWN Entry -- a PR that narrows this
# check's own pre_globs below its real import closure is the PR under which the auditor stops
# seeing part of the tree it exists to audit. Names the MECHANISM, never a protected set: no
# per-check roster constant is introduced (Decision 187 points 1/2/6; Decision 169's OD invariants
# stay count-independent) -- the raise below re-derives "every tracked .py file" from git on each
# call rather than snapshotting a list.
_PRE_GLOB_CLOSURE_GATE: str = "validate_pre_glob_closure"


class AuditorClosureError(RuntimeError):
    """Raised by pre_sequence() when the pre-glob closure auditor's own Entry
    (registry._PRE_GLOB_CLOSURE_GATE) declares pre_globs that do not cover every git-tracked .py
    file."""


def _pre_glob_match(path: str, glob: str) -> bool:
    """Replica of scripts/validate.py::_pre_glob_match / scripts.checks.deps.
    validate_pre_glob_closure._glob_match, scoped to this one fixed-point assertion. Not imported:
    registry.py must not depend on either module (validate.py imports registry.py for dispatch,
    and validate_pre_glob_closure imports registry.py to read _ALL_ENTRIES), so a third import
    edge from here would each be a cycle."""
    if fnmatch.fnmatch(path, glob):
        return True
    return glob.startswith("**/") and fnmatch.fnmatch(path, glob[3:])


ROLE_PREFIX = "role:"


class BadRoleGlob(PathRoleError):
    """A role: pattern has the wrong form for its role."""


def role_name(glob: str) -> str | None:
    """The role a pattern names, or None for a plain glob."""
    return glob[len(ROLE_PREFIX) :].partition("/")[0] if glob.startswith(ROLE_PREFIX) else None


def expand(glob: str, rel_of: Callable[[str], str]) -> str:
    """The plain glob behind a pattern; PathRoleError when its role has no path or its form does not fit the role."""
    name = role_name(glob)
    if name is None:
        if glob.lstrip().lower().startswith(ROLE_PREFIX):
            raise BadRoleGlob(f"{glob!r}: the prefix is written {ROLE_PREFIX!r}, in lower case and with nothing before it")
        return glob
    rel = rel_of(name)
    slash, tail = glob[len(ROLE_PREFIX) + len(name) :][:1], glob[len(ROLE_PREFIX) + len(name) + 1 :]
    if rel.endswith("/"):
        if not tail:
            raise BadRoleGlob(f"{glob!r}: {name} is a directory role, so the pattern needs a tail ({ROLE_PREFIX}{name}/**)")
        if {"", ".", ".."} & set(tail.removesuffix("/").split("/")):
            raise BadRoleGlob(f"{glob!r}: an empty, . or .. segment matches no tracked file")
        return rel + tail
    if slash:
        raise BadRoleGlob(f"{glob!r}: {name} is a file role, so the pattern takes no tail")
    return rel


def expander(rel_of: Callable[[str], str]) -> Callable[[str], str]:
    """expand() over one reading of the roles: role_rel for the running project, scripts.paths.at_ref.tree_rel for one tree."""
    return lambda glob: expand(glob, rel_of)


def entry_globs(entry: Entry) -> tuple[str, ...] | None:
    """An Entry's pre_globs as plain globs, a role: pattern resolved in the running project; the one way to read them for
    matching. None, so the check always runs, when the Entry is ungated or a role has no path here: skipping the check
    would hide what it guards, and validate_check_manifests refuses a pattern that can't resolve."""
    if entry.pre_globs is None:
        return None
    try:
        return tuple(map(expander(role_rel), entry.pre_globs))
    except (PathRoleError, ProjectRootNotFound) as exc:
        print(f"registry: {entry.name} runs on every change: {exc}", file=sys.stderr)
        return None


def _assert_pre_glob_closure_gate_intact(entries: dict[str, Entry]) -> None:
    """No-op when the auditor's Entry is absent or ungated (pre_globs=None already covers
    everything) -- this fixed point only governs a NARROWED glob tuple. A `git ls-files` failure
    SKIPS this assertion rather than raising: an unmeasurable corpus must not be treated as an
    uncovered one (Decision 55), and pre_sequence() has no accounting channel of its own to
    declare a loud skip through -- the live gate itself (validate_pre_glob_closure, which shares
    this exact `git ls-files` dependency) is what surfaces a git-unavailable environment."""
    gate = entries.get(_PRE_GLOB_CLOSURE_GATE)
    globs = entry_globs(gate) if gate is not None else None
    if globs is None:
        return
    tracked = _common.run(
        ["git", "ls-files", "--", "*.py"], capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT
    )
    if tracked.returncode != 0:
        return
    # Filtered client-side to `.py`-suffixed paths, never trusting the pathspec alone -- an
    # unrelated caller's mocked `_common.run` (many exist across the suite, stubbing git for their
    # OWN unrelated purpose) can return arbitrary stdout regardless of the argv this call passed,
    # and this assertion must not misread that as a real uncovered .py file.
    tracked_py = [path for path in tracked.stdout.splitlines() if path.endswith(".py")]
    uncovered = [path for path in tracked_py if not any(_pre_glob_match(path, g) for g in globs)]
    if uncovered:
        raise AuditorClosureError(
            f"the pre-glob closure auditor's own Entry ({_PRE_GLOB_CLOSURE_GATE!r}) declares pre_globs="
            f"{globs!r}, which do not cover {len(uncovered)} tracked .py file(s) (e.g. {uncovered[:5]}) -- "
            "widen it back to at least the ('**/*.py', 'scripts/checks/**') union. A narrower Entry here is "
            "the PR under which this closure floor stops seeing part of the tree it audits."
        )


def _entries_by_domain() -> dict[str, list[Entry]]:
    by_domain: dict[str, list[Entry]] = {}
    for entry in _ALL_ENTRIES.values():
        domain = entry.module.split(".")[2]
        by_domain.setdefault(domain, []).append(entry)
    return by_domain


def pre_sequence() -> list[Step]:
    """The --pre (fast) tier, in the exact order main() runs them."""
    by_domain = _entries_by_domain()
    steps = [_s(name) for name in _PRE_TIER_LEADING_SCAFFOLDS]
    for domain in _PRE_DOMAIN_ORDER:
        for entry in by_domain.get(domain, []):
            if entry.pre:
                steps.append(_c(entry.name, pre_globs=entry_globs(entry)))
    steps.extend(_s(name) for name in _PRE_TIER_TRAILING_SCAFFOLDS)
    _assert_weakening_gate_intact(steps, pre_tier=True)
    _assert_pre_glob_closure_gate_intact(_ALL_ENTRIES)
    return steps


def full_sequence() -> list[Step]:
    """The full (default, no-flag) tier, in the exact order main() runs them.

    Spans the whole main() default-scope body: ensure_fresh_dq_results,
    validate_verification_harness, run_python_checks, the terraform block,
    run_dependency_checks + validate_requirements, and the all-files precommit run.
    """
    by_domain = _entries_by_domain()
    steps: list[Step] = []
    for scaffold_name, segment in _FULL_TIER_SKELETON:
        steps.append(_s(scaffold_name))
        if segment is None:
            continue
        for domain in _FULL_SEGMENT_DOMAIN_ORDER[segment]:
            for entry in by_domain.get(domain, []):
                if entry.full_segment == segment:
                    steps.append(_c(entry.name))
    _assert_weakening_gate_intact(steps, pre_tier=False)
    return steps
