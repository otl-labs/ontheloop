"""Plan amendment provenance (rec-6349): a build does not amend the plan it builds.

The rule is docs/contracts/implement-scope-boundary.yaml's (implementing_plan_bookkeeping.amendment_provenance and
deviation_trigger). The sessions compared are the ones git already names, in the Claude-Session trailers of the commits
that created and amended the plan; no id is written to a file.

Amendment leg: a diff that changes a merged, unbuilt plan beyond permitted_field_edits comes from a session that created
or earlier amended that plan, or adds a hand-over line to its context (it records the coordinator's routing and grants
nothing itself). Build leg: a diff that flips implementation_declared comes from no session that amended the plan without
having created it, so a hand-over line a build wrote for itself does not help it.

It stops the shortcut, not an evasion: a commit without a trailer is noted, never failed (rec-6050 owns the trailers),
a plan moved to a new name counts as new (rec-6264), and nobody checks that the coordinator routed a hand-over.

A malformed trailer value names a session like any other, so it counts as another session. An uncommitted change with no
session key in the environment names none: it is noted and not judged (rec-6050).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from scripts.checks import _common, registry
from scripts.personas.route import is_revision, permitted_fields
from scripts.session.merge_checks import pr_class
from scripts.session.session_trailer import TrailerReadError, branch_keys, own_key, trailer_keys

HANDOVER = "Amendment hand-over: "
_MIN_REASON = 20
_ID = re.compile(r"\b(?:session|cse|cmsg)_\w{8,}")
_REPORT = "stop, hold the branch and send the plan-defect report (implement-scope-boundary.yaml deviation_trigger.escalation)"


class _HistoryError(Exception):
    pass


@dataclass(frozen=True)
class _Commit:
    sha: str
    sessions: frozenset[str]
    created: bool
    plans_only: bool


@dataclass
class _History:
    creators: set[str] = field(default_factory=set)
    amendments: list[_Commit] = field(default_factory=list)

    def owners(self) -> set[str]:
        return self.creators.union(*(c.sessions for c in self.amendments))


def _git(root: Path, *args: str) -> str:
    result = _common.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=root)
    if result.returncode != 0:
        raise _HistoryError((result.stderr or "").strip()[:300] or f"git {args[0]} exited {result.returncode}")
    return result.stdout


def _commits(root: Path, plan: str, *revs: str) -> list[_Commit]:
    log = _git(root, "log", *revs, "--full-diff", "--no-renames", "--name-status", "--format=%x02%H%x01%B%x03", "--", plan)
    found = []
    for record in log.split("\x02")[1:]:
        head, _, names = record.partition("\x03")
        sha, _, message = head.partition("\x01")
        rows = [line.split("\t", 1) for line in names.splitlines() if "\t" in line]
        found.append(
            _Commit(
                sha=sha,
                sessions=frozenset(trailer_keys(message)),
                created=["A", plan] in rows,
                plans_only=pr_class({path for _, path in rows}) == "plan",
            )
        )
    return found


def _history(root: Path, base: str, plan: str) -> _History:
    history = _History()
    for commit in _commits(root, plan, base, "--first-parent"):
        if commit.created:
            history.creators = set(commit.sessions)
            break
        if commit.plans_only:
            history.amendments.append(commit)
    return history


def _uncommitted(root: Path, plan: str, environ: Mapping[str, str]) -> set[str]:
    own = own_key(environ)
    return {own} if own and _git(root, "status", "--porcelain", "--", plan).strip() else set()


def _handover_lines(text: str) -> Counter[str]:
    doc = yaml.safe_load(text)
    context = doc.get("context") if isinstance(doc, dict) else None
    return Counter(row for row in context or [] if isinstance(row, str) and row.startswith(HANDOVER))


def _handover_problem(before: str, after: str) -> str | None:
    added = list((_handover_lines(after) - _handover_lines(before)).elements())
    if not added:
        return f"add a context line that starts '{HANDOVER}' and says why the plan's own planner does not make this change"
    if any(_ID.search(line) for line in added):
        return "the hand-over line names a session or message id; say it in words"
    if all(len(line.removeprefix(HANDOVER).strip()) < _MIN_REASON for line in added):
        return "the hand-over line gives no reason"
    return None


def _judge_amendment(
    root: Path, base: str, plan: str, plans_only: bool, environ: Mapping[str, str], failed: list[str]
) -> None:
    before, after = _git(root, "show", f"{base}:{plan}"), (root / plan).read_text(encoding="utf-8")
    if not is_revision(before, after, permitted_fields(root)):
        return
    history = _history(root, base, plan)
    sessions = _uncommitted(root, plan, environ).union(*(c.sessions for c in _commits(root, plan, f"{base}..HEAD")))
    if not history.creators or not sessions:
        print(f"  NOTE: {plan}: {'its creating commit' if sessions else 'this change'} names no session; not judged.")
        return
    if sessions <= history.owners():
        return
    if not plans_only:
        failed.append(
            f"plan amendment {plan}: a session that did not write this plan changes it beside other files. A build changes "
            f"only permitted_field_edits; for more, {_REPORT}. "
            "A planner: land the amendment as its own plan pull request first"
        )
    elif problem := _handover_problem(before, after):
        failed.append(
            f"plan amendment {plan}: written by a session that neither created nor earlier amended this plan. "
            f"A build: {_REPORT}. A planner to whom the coordinator handed the plan: {problem}"
        )


def _judge_build(root: Path, base: str, plan: str, environ: Mapping[str, str], failed: list[str]) -> None:
    history = _history(root, base, plan)
    if not history.creators:
        print(f"  NOTE: {plan}: its creating commit names no session; not judged.")
        return
    builders = branch_keys(root, base, "HEAD") | _uncommitted(root, plan, environ)
    permitted = permitted_fields(root)
    for commit in history.amendments:
        if not (commit.sessions & builders) - history.creators:
            continue
        before, after = (_git(root, "show", f"{ref}:{plan}") for ref in (f"{commit.sha}^", commit.sha))
        if is_revision(before, after, permitted):
            failed.append(
                f"plan amendment {plan}: this build comes from a session that amended the plan in {commit.sha[:8]} without "
                "having created it. Report it to the coordinator: another session lands the build from a branch of its own"
            )


@registry.register("validate_plan_amendment_provenance", owner="platform")
def validate_plan_amendment_provenance(
    failed: list[str], root: Path | None = None, environ: Mapping[str, str] | None = None
) -> None:
    print("\n=== Plan amendment provenance (rec-6349) ===")
    root = root if root is not None else _common.ROOT
    environ = environ if environ is not None else os.environ
    if _common.push_context_base(root) is not None:
        registry.skipped("judged on the pull request; after the merge a range can hold several")
        return
    base = _common.status_diff_base(root)
    if base is None:
        registry.skipped("diff base unreachable")
        return
    changed = _common.get_status_aware_diff(root)
    plans = sorted({p for s, p in changed if s == "M" and _common.PLAN_PATH_RE.match(p)})
    unbuilt = [p for p in plans if not _common._plan_declared_at_ref(p, root, base)]
    if not unbuilt:
        print("  PASS: no merged, unbuilt plan in the diff.")
        registry.examined(0, unit="plans")
        return
    problems: list[str] = []
    try:
        if _git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
            registry.skipped("shallow history: the plan's earlier commits cannot be read")
            return
        flipped = set(_common.resolve_declared_plans(unbuilt, root, base))
        plans_only = pr_class({p for _, p in changed}) == "plan"
        for plan in unbuilt:
            if plan in flipped:
                _judge_build(root, base, plan, environ, problems)
            else:
                _judge_amendment(root, base, plan, plans_only, environ, problems)
    except (_HistoryError, TrailerReadError, OSError, yaml.YAMLError) as exc:
        problems.append(f"plan amendment provenance: could not read the plans or their history: {exc}")
    for problem in problems:
        print(f"  FAIL {problem}")
    failed.extend(problems)
    registry.examined(len(unbuilt), unit="plans")
