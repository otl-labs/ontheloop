"""Fast-tier re-run of the graduated records that name a file the change touches (rec-8026).

validate_graduated_rerun runs every live record after the merge. This pre-only check runs, before it, the records whose
check_spec or guard_target names an added, edited or deleted file, by its path or by its dotted module name. Three limits
keep the time small and leave the rest to the run on main, by name in the log: a file that more than MAX_RECORDS_PER_FILE
records to be executed name, a record still running after RECORD_LIMIT_S, and one not started within START_WITHIN_S.
A record that is red on the change's base too never fails the change: merging does not wait on main's colour. Records on
the known_red role's list pass. Paths under the plans role are left out here: validate_graduated_rerun_plan_readers runs
the records that read plans.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from scripts.checks import _common, registry
from scripts.checks._enforces import enforces
from scripts.checks.verification import validate_graduated_rerun as rerun
from scripts.checks.verification.validate_graduated_rerun_plan_readers import reads_plans
from scripts.paths import role_rel
from scripts.verification_graduation import GraduationError, git_worktree, load_entries

MAX_RECORDS_PER_FILE = 25
RECORD_LIMIT_S = 10
START_WITHIN_S = 20
_LABEL = "graduated records that name a changed file"
_TOKEN_RE = re.compile(r"[\w.@+/-]+")


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def names_in(row: dict) -> set[str]:
    """Every path and dotted name the record's check_spec and guard_target spell, each dotted name with its parents."""
    found: set[str] = set()
    for text in _strings([row.get("check_spec"), row.get("guard_target")]):
        for token in _TOKEN_RE.findall(text):
            name = token.removeprefix("./").strip("/").rstrip(".")
            found.add(name)
            if "/" not in name:
                parts = name.split(".")
                found.update(".".join(parts[:end]) for end in range(2, len(parts)))
    return found


def _spellings(path: str) -> set[str]:
    if not path.endswith(".py"):
        return {path}
    return {path, path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")}


def _changed_paths(root: Path) -> set[str] | None:
    """Added, edited, deleted and untracked paths, read with -z so that no name comes back quoted.

    None when git fails or gives no base: a diff against HEAD would miss what is committed and pass quietly.
    """
    base = _common.status_diff_base(root)
    if base is None:
        return None
    names: set[str] = set()
    for command in (
        ["git", "diff", "--name-only", "--no-renames", "-z", base],
        ["git", "ls-files", "-z", "--others", "--exclude-standard"],
    ):
        listed = _common.run(command, capture_output=True, text=True, encoding="utf-8", cwd=root)
        if listed.returncode != 0:
            return None
        names.update(name for name in listed.stdout.split("\0") if name)
    return names


def _select(root: Path, changed: set[str]) -> set[str]:
    """The ids of the records to judge. A file over the limit keeps its suite-covered records, which cost no execution."""
    plans = role_rel("plans").rstrip("/") + "/"
    rows = {str(row.get("check_id", "")): row for row in load_entries(root)}
    if any(path.startswith(plans) for path in changed):
        rows = {check_id: row for check_id, row in rows.items() if not reads_plans(row)}
    named = {check_id: names_in(row) for check_id, row in rows.items()}
    chosen: set[str] = set()
    for path in sorted(p for p in changed if not p.startswith(plans)):
        spellings = _spellings(path)
        hits = {check_id for check_id, names in named.items() if names & spellings}
        executed = {check_id for check_id in hits if rerun._static_verdict(rows[check_id], root) is None}
        if len(executed) > MAX_RECORDS_PER_FILE:
            print(f"left to main: {len(executed)} records name {path} (limit {MAX_RECORDS_PER_FILE} a file)")
            hits -= executed
        chosen |= hits
    return chosen


def _evaluate(root: Path, ids: set[str]) -> list[rerun.Outcome]:
    return rerun.evaluate(
        root, select=lambda row: row.get("check_id") in ids, limit_s=RECORD_LIMIT_S, start_within_s=START_WITHIN_S
    )


def _on_base(root: Path, ids: set[str]) -> tuple[set[str], set[str]]:
    """(red, unanswered) for `ids` on the change's base. Both empty when git cannot give the base, so nothing is excused."""
    base = _common.status_diff_base(root)
    if base is None:
        return set(), set()
    try:
        with git_worktree(base, repo_root=root) as tree:
            outcomes = _evaluate(tree, ids)
    except GraduationError as exc:
        print(f"the base could not be read, so no failure is excused: {exc}")
        return set(), set()
    return {o.check_id for o in outcomes if o.red}, {o.check_id for o in outcomes if o.over_limit}


@registry.register("validate_graduated_rerun_changed_files", owner="platform")
@enforces(
    "otl-341#c1",
    why="A saved check about a file you changed fails after the merge as well, so fix the file now, before main turns red.",
)
def validate_graduated_rerun_changed_files(failed: list[str], root: Path | None = None) -> None:
    tree = Path(root) if root is not None else _common.ROOT
    print(f"=== {_LABEL} ===")
    changed = _changed_paths(tree)
    if changed is None:
        failed.append(f"{_LABEL}: git diff failed or git gave no base, so the change cannot be read")
        registry.examined(0, unit="graduated_records")
        return
    listed, problem = rerun._load_known_red(tree)
    if listed is None:
        failed.append(problem)
        registry.failure_detail([f"known_red.yaml: {problem}"])
        listed = []
    chosen = _select(tree, changed)
    outcomes = _evaluate(tree, chosen)
    for o in outcomes:
        if o.load_sensitive:
            print(f"load-sensitive (failed in the pool, passed alone): {o.check_id}")
        if o.over_limit:
            print(f"left to main: {o.check_id} {o.detail}")
    red = {o.check_id: o for o in outcomes if o.red and o.check_id not in listed}
    inherited, unanswered = _on_base(tree, set(red)) if red else (set(), set())
    for check_id in sorted(inherited):
        print(f"{check_id} is red on the base too; not this change's")
    for check_id in sorted(unanswered):
        print(f"left to main: {check_id} is red here, and the base did not answer in time")
    new = {check_id: o for check_id, o in red.items() if check_id not in inherited | unanswered}
    details = [f"{check_id}: {o.detail}" for check_id, o in new.items()]
    failed.extend(
        f"graduated record {check_id} (guard_target {o.guard_target}) is red: {o.detail}" for check_id, o in new.items()
    )
    if details:
        registry.failure_detail(details)
    print(f"{len(outcomes)} graduated_records examined, {len(details)} newly red")
    registry.examined(len(outcomes), unit="graduated_records")
