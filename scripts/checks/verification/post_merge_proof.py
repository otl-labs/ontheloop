"""Rules library for the post-merge proof contract (docs/contracts/post-merge-proof.yaml), shared by
validate_post_merge_proof, validate_merge_step and scripts.session.merge_step_proof."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from scripts import contract_rules
from scripts.checks import _common
from scripts.checks.verification import proof_file
from scripts.paths.roles import role_table

RESULTS = ("PASS", "FAIL", "UNPROVEN")
_TOP_KEYS = {"plan", "implementation_merge", "rows"}
_ROW_KEYS = {"step", "result", "sha", "evidence_url", "at", "rec"}
_AT_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_REC_RE = re.compile(r"rec-[0-9]+")


def contract_path() -> str:
    return role_table()["post_merge_proof_contract"].path


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")


def evidence_shapes(root: Path) -> list[re.Pattern[str]]:
    """The contract's allowed evidence_url shapes, compiled. Raises ValueError when the list is unreadable."""
    try:
        data = yaml.safe_load((root / contract_path()).read_text(encoding="utf-8"))
        shapes = data["evidence_url_shapes"]
        patterns = [re.compile(str(row["pattern"])) for row in shapes]
    except (OSError, yaml.YAMLError, KeyError, TypeError, re.error) as exc:
        raise ValueError(f"{contract_path()}: evidence_url_shapes unreadable: {type(exc).__name__}: {exc}") from exc
    if not patterns:
        raise ValueError(f"{contract_path()}: evidence_url_shapes is empty")
    return patterns


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _row_shape(index: int, row: Any) -> list[str]:
    where = f"rows[{index}]"
    if not isinstance(row, dict):
        return [f"{where}: not a mapping"]
    errors = [f"{where}: unknown key {k!r}" for k in sorted(set(row) - _ROW_KEYS, key=str)]
    if not _int(row.get("step")):
        errors.append(f"{where}: step must be an int")
    if row.get("result") not in RESULTS:
        errors.append(f"{where}: result must be one of {', '.join(RESULTS)}")
    at = row.get("at")
    if not isinstance(at, str) or not _AT_RE.fullmatch(at):
        errors.append(f"{where}: at must be a quoted ISO-8601 string ending in Z")
    for key in ("sha", "evidence_url", "rec"):
        if key in row and row[key] is not None and not isinstance(row[key], str):
            errors.append(f"{where}: {key} must be a string")
    sha = row.get("sha")
    if isinstance(sha, str) and not proof_file.SHA_RE.fullmatch(sha):
        errors.append(f"{where}: sha must be a full 40-hex lowercase sha")
    rec = row.get("rec")
    if isinstance(rec, str) and not _REC_RE.fullmatch(rec):
        errors.append(f"{where}: rec must look like rec-NNNN")
    result = row.get("result")
    if result in ("PASS", "FAIL"):
        errors.extend(f"{where}: {result} row needs {k}" for k in ("sha", "evidence_url") if not row.get(k))
    if result in ("FAIL", "UNPROVEN") and not row.get("rec"):
        errors.append(f"{where}: {result} row needs the open rec that owns the proof")
    if result == "PASS" and row.get("rec"):
        errors.append(f"{where}: PASS row carries no rec")
    return errors


def shape_errors(proof: Any, slug: str) -> list[str]:
    if not isinstance(proof, dict):
        return ["proof file is not a mapping"]
    errors = [f"unknown key {k!r}" for k in sorted(set(proof) - _TOP_KEYS, key=str)]
    errors += [f"missing key {k!r}" for k in sorted(_TOP_KEYS - set(proof))]
    if "plan" in proof and proof["plan"] != slug:
        errors.append(f"plan {proof['plan']!r} != the path's slug {slug!r}")
    merge = proof.get("implementation_merge")
    if "implementation_merge" in proof and not (isinstance(merge, str) and proof_file.SHA_RE.fullmatch(merge)):
        errors.append("implementation_merge must be a full 40-hex lowercase sha, never a ref name or abbreviation")
    rows = proof.get("rows")
    if "rows" in proof:
        if not isinstance(rows, list):
            errors.append("rows must be a list")
        else:
            for index, row in enumerate(rows):
                errors.extend(_row_shape(index, row))
    return errors


def parse_plan_text(text: str) -> Any:
    """yaml.safe_load's verdict, through libyaml when the text holds no tab.

    libyaml accepts a tab outside a quoted scalar (for example "a:\tb") where the pure loader raises ScannerError,
    so tab-bearing text keeps the pure loader and a caller catching yaml.YAMLError reads yaml.safe_load's verdict.
    """
    if "\t" in text:
        return yaml.safe_load(text)
    return contract_rules.parse_yaml(text)


def load_plan_file(path: Path) -> Any:
    """parse_plan_text over one plan file, for a command that reads every plan."""
    return parse_plan_text(path.read_text(encoding="utf-8"))


def plan_logs(plan_rels: list[str], root: Path, ref: str) -> dict[str, list[str]] | None:
    """Each plan's first-parent commits (newest first) from one git log; None when git rejects the call."""
    if not plan_rels:
        return {}
    out = _git(
        root,
        "-c",
        "core.quotePath=false",
        "log",
        "--first-parent",
        "--diff-merges=first-parent",
        "--no-renames",
        "--format=%x00%H",
        "--name-only",
        ref,
        "--",
        # Folders, not files: git matches every changed path against each pathspec, and 159 files cost 20 times as much.
        *sorted({str(PurePosixPath(rel).parent) for rel in plan_rels}),
    )
    if out.returncode != 0:
        return None
    logs: dict[str, list[str]] = {rel: [] for rel in plan_rels}
    for chunk in out.stdout.split("\x00"):
        lines = chunk.splitlines()
        if not lines:
            continue
        for line in lines[1:]:
            if line in logs:
                logs[line].append(lines[0])
    return logs


def implementation_flip(plan_rel: str, root: Path, ref: str, shas: list[str] | None = None) -> str | None:
    """The latest first-parent commit where implementation_declared reads true and its parent reads false."""
    if shas is None:
        log = _git(root, "log", "--first-parent", "--format=%H", ref, "--", plan_rel)
        shas = log.stdout.split() if log.returncode == 0 else []
    for sha in shas:
        if _common._plan_declared_at_ref(plan_rel, root, sha, parse_plan_text) and not _common._plan_declared_at_ref(
            plan_rel, root, f"{sha}^", parse_plan_text
        ):
            return sha
    return None


def _scope_files(plan: dict[str, Any]) -> set[str]:
    return {s["file"] for s in plan.get("scope") or [] if isinstance(s, dict) and isinstance(s.get("file"), str)}


def implementation_merge_errors(plan: dict[str, Any], proof: dict[str, Any], root: Path, ref: str) -> list[str]:
    slug = str(proof.get("plan"))
    rel = proof_file.plan_rel(slug)
    flip = implementation_flip(rel, root, ref)
    if flip is None:
        return [f"{rel}: no commit flips implementation_declared at {ref}"]
    errors: list[str] = []
    if proof.get("implementation_merge") != flip:
        errors.append(f"implementation_merge {proof.get('implementation_merge')!r} != the plan's flip {flip}")
    diff = _git(root, "diff", "--name-only", f"{flip}^", flip)
    if diff.returncode != 0:
        diff = _git(root, "show", "--name-only", "--format=", flip)
    changed = set(diff.stdout.split())
    if diff.returncode != 0 or not changed & (_scope_files(plan) - {rel}):
        errors.append(f"the flip {flip} changes no scope file other than the plan (a closure-only flip fails closed)")
    return errors


def _step_map(plan: dict[str, Any] | None) -> dict[Any, tuple[Any, Any]]:
    out: dict[Any, tuple[Any, Any]] = {}
    for step in (plan or {}).get("verification_plan") or []:
        if isinstance(step, dict):
            out[step.get("step")] = (step.get("after_merge"), step.get("after_merge_due_days"))
    return out


def gated_set_change(base_plan: dict[str, Any], head_plan: dict[str, Any]) -> list[str]:
    """Differences in the gated steps of a declared proof-gated plan (callers guard on declared and gated)."""
    base, head = _step_map(base_plan), _step_map(head_plan)
    base_gated, head_gated = set(proof_file.gated_steps(base_plan)), set(proof_file.gated_steps(head_plan))
    errors = [f"gated step {s} dropped or renumbered" for s in sorted(base_gated - head_gated)]
    errors += [f"gated step {s} added" for s in sorted(head_gated - base_gated)]
    errors += [
        f"step {s} changed after_merge or after_merge_due_days"
        for s in sorted(base_gated & head_gated)
        if base.get(s) != head.get(s)
    ]
    return errors


def _is_ancestor(root: Path, older: str, newer: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", older, newer).returncode == 0


def row_errors(
    plan: dict[str, Any],
    proof: dict[str, Any],
    base_proof: dict[str, Any] | None,
    root: Path,
    head: str,
    shapes: list[re.Pattern[str]],
) -> list[str]:
    errors: list[str] = []
    rows = [r for r in proof.get("rows") or [] if isinstance(r, dict)]
    steps = [r.get("step") for r in rows]
    gated = proof_file.gated_steps(plan)
    for step in sorted({s for s in steps if steps.count(s) > 1}, key=str):
        errors.append(f"duplicate row for step {step}")
    if set(steps) != set(gated):
        errors.append(f"rows cover steps {sorted(set(steps), key=str)}, the plan gates {sorted(gated)}")
    merge = proof.get("implementation_merge")
    # On a pull request HEAD is the merge ref, which still holds branch commits the squash merge drops.
    remedy = (
        ""
        if head == "HEAD"
        else (
            ": fetch and update origin/main; if it still fails, cite implementation_merge or another main commit, "
            "never the proof PR's own commit (a squash merge drops it)"
        )
    )
    ref = head if head == "HEAD" else f"the diff base {head}"
    for row in rows:
        sha, url = row.get("sha"), row.get("evidence_url")
        if isinstance(sha, str) and isinstance(merge, str):
            if not _is_ancestor(root, merge, sha):
                errors.append(f"step {row.get('step')}: sha does not descend from implementation_merge")
            if not _is_ancestor(root, sha, head):
                errors.append(f"step {row.get('step')}: sha is not an ancestor of {ref}{remedy}")
        if isinstance(url, str) and not any(p.fullmatch(url) for p in shapes):
            errors.append(f"step {row.get('step')}: evidence_url does not match a contract shape")
    if base_proof is not None:
        if base_proof.get("implementation_merge") != merge:
            errors.append("implementation_merge changed from the base")
        errors += [
            f"step {b.get('step')}: base PASS row changed or deleted"
            for b in base_proof.get("rows") or []
            if isinstance(b, dict) and b.get("result") == "PASS" and b not in rows
        ]
    return errors


def expected_trailer(
    plan: dict[str, Any], proof_at_base: dict[str, Any] | None, proof_at_head: dict[str, Any] | None
) -> list[str]:
    """The recs the Resolves trailer must name on this diff."""
    bundled = [str(r) for r in plan.get("bundled_recommendations") or []]
    if not proof_file.is_proof_gated(plan):
        return bundled
    steps = proof_file.gated_steps(plan)
    first = proof_file.all_pass(proof_at_head, steps) and not proof_file.all_pass(proof_at_base, steps)
    return bundled if first else []


def _own_rec_pattern(rec: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(rec)}(?![0-9])")


def circular_steps(plan: dict[str, Any] | None) -> list[str]:
    """One self-explaining message per gated step whose command names one of the plan's own bundled recs.

    A proof-gated plan's bundled recs close, and its Resolves trailer lands, only at the first all-PASS proof merge, so
    a gated step that reads the rec closed or finds the merge by that trailer can never pass. Malformed input fails
    closed; an absent command key is validate_plan_documents' concern."""
    plan = plan or {}
    recs = plan.get("bundled_recommendations")
    if recs is None:
        recs = []
    if not isinstance(recs, list) or not all(isinstance(r, str) for r in recs):
        return ["bundled_recommendations is present but not a list of strings (the plan cannot be checked)"]
    gated = set(proof_file.gated_steps(plan))
    messages: list[str] = []
    for step in plan.get("verification_plan") or []:
        if not isinstance(step, dict) or step.get("step") not in gated or "command" not in step:
            continue
        number, command = step["step"], step["command"]
        if not isinstance(command, str):
            messages.append(f"step {number}: command is not a string (the plan cannot be checked)")
            continue
        named = [r for r in recs if _own_rec_pattern(r).search(command)]
        if named:
            messages.append(
                f"step {number}: its command names its own bundled rec(s) {', '.join(named)}. A proof-gated plan's "
                "bundled recs close, and its Resolves trailer lands, only at the first all-PASS proof merge, which "
                "needs this step's PASS first, so the step cannot pass by this plan's own proof route. Fix: keep the "
                "step's number, after_merge and after_merge_due_days, make it prove the merge with a check on main "
                "(such as the acceptance node passing on origin/main at the implementation merge), and drop any "
                "rec-closed read (the merge closeout proves closure; docs/contracts/post-merge-proof.yaml authoring)."
            )
    return messages


def own_rec_read_steps(plan: dict[str, Any] | None, base_plan: dict[str, Any] | None) -> list[str]:
    """One self-explaining message per new or edited ungated post-deploy step naming one of the plan's own bundled recs.

    Before merge such a rec reads open and no reader runs the step after, so it can never pass; gated steps are
    circular_steps' case. A step is new when base_plan is None or no base step with its number has the same command.
    Malformed input fails closed like circular_steps."""
    plan = plan or {}
    recs = plan.get("bundled_recommendations")
    if recs is None:
        recs = []
    if not isinstance(recs, list) or not all(isinstance(r, str) for r in recs):
        return ["bundled_recommendations is present but not a list of strings (the plan cannot be checked)"]
    gated = set(proof_file.gated_steps(plan))
    unchanged = {
        (b.get("step"), b.get("command")) for b in (base_plan or {}).get("verification_plan") or [] if isinstance(b, dict)
    }
    messages: list[str] = []
    for step in plan.get("verification_plan") or []:
        if not isinstance(step, dict) or step.get("phase") != "post-deploy" or step.get("after_merge"):
            continue
        if step.get("step") in gated or "command" not in step:
            continue
        number, command = step.get("step"), step["command"]
        if not isinstance(command, str):
            messages.append(f"step {number}: command is not a string (the plan cannot be checked)")
            continue
        if base_plan is not None and (number, command) in unchanged:
            continue
        named = [r for r in recs if _own_rec_pattern(r).search(command)]
        if named:
            messages.append(
                f"step {number}: its command names its own bundled rec(s) {', '.join(named)}. Before merge the rec "
                "reads open and no reader runs a post-deploy step after merge, so the step can never pass. Fix: drop "
                "the step; the merge closeout proves closure (docs/contracts/post-merge-proof.yaml authoring, "
                "step_shapes)."
            )
    return messages


def main(argv: list[str] | None = None) -> int:
    """`--circular <plan path>...`: print each circular_steps message; exit 1 on any, 0 on none, 2 on an unreadable plan."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] != "--circular":
        print("usage: post_merge_proof --circular <plan path>...", file=sys.stderr)
        return 2
    status = 0
    for path in args[1:]:
        try:
            plan = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            print(f"{path}: unreadable: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        if not isinstance(plan, dict):
            print(f"{path}: not a mapping", file=sys.stderr)
            return 2
        for message in circular_steps(plan):
            print(f"{path}: {message}")
            status = status or 1
    return status


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
# timing trial, never merged
