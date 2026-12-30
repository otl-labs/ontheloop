"""Read-only picks and tally for the after-merge Claude audit of plan_critic (rec-6278).

The registered rules are docs/contracts/persona-dual-run.yaml samples.plan_critic. Neither command writes a file or calls
the network. A refusal prints one class word (and the record file or merge sha) and exits 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from scripts.paths import role_rel, roots
from scripts.personas.dual_run import registration

_SHA = r"^[0-9a-f]{40}$"
_REF = r"^\S+$"
STRATA = ("higher", "small")
PLANS = ("all", "new")
LARGE_SCOPE = 12


class SampleError(RuntimeError):
    """A typed refusal; the message is a class word, with the file or sha it names."""


@dataclass(frozen=True)
class Rules:
    size: int
    pause: int | None
    k: dict[str, int]
    starts: dict[str, str]
    records_dir: str
    rulings: list[str]
    natures: list[str]
    cause_classes: list[str]


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ruling: str
    nature: str | None
    cause_class: str | None
    self_consistency: StrictBool


class AuditRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merge_sha: str = Field(pattern=_SHA)
    plan: str
    stratum: Literal["higher", "small"]
    batch_start: str = Field(pattern=_SHA)
    audit_verdict: Literal["PROCEED", "REVISE"]
    critic_turn_warned: StrictBool | None
    audit_run_ref: str = Field(pattern=_REF)
    judge_run_ref: str | None = Field(pattern=_REF)
    findings: list[Finding]
    audited_on: date
    registration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _plan_slug(path: str) -> str | None:
    match = re.match(rf"^{re.escape(role_rel('plans'))}PLAN-([^/]+)\.yaml$", path)
    return match.group(1) if match else None


def load_rules(root: Path) -> Rules:
    try:
        doc = yaml.safe_load((root / registration.PATH).read_text(encoding="utf-8"))
        sample = doc["samples"]["plan_critic"]
        records = sample["records"]
        pause = sample["batch"]["pause_at_misses"]
        starts = sample["batch"]["starts"]
        rules = Rules(
            size=int(sample["batch"]["size"]),
            pause=pause,
            k={s: int(sample["k"][s]) for s in STRATA},
            starts={row["sha"]: row["plans"] for row in starts},
            records_dir=str(Path(records["path"]).parent),
            rulings=list(records["ruling"]),
            natures=list(records["nature"]),
            cause_classes=list(doc["personas"]["plan_critic"]["disposition"]["cause_class"]),
        )
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError):
        raise SampleError("registration_invalid") from None
    bad_pause = rules.pause is not None and (type(rules.pause) is not int or rules.pause < 1)
    bad_starts = len(rules.starts) != len(starts) or not all(
        re.fullmatch(_SHA, str(sha)) and plans in PLANS for sha, plans in rules.starts.items()
    )
    if bad_pause or bad_starts or min(rules.size, *rules.k.values()) < 1:
        raise SampleError("registration_invalid")
    return rules


def _consistent(record: AuditRecord, name: str, rules: Rules) -> bool:
    if name != f"{record.merge_sha[:12]}.yaml" or _plan_slug(record.plan) is None:
        return False
    if (record.audit_verdict == "PROCEED") == bool(record.findings):
        return False
    if (record.judge_run_ref is None) != (not record.findings):
        return False
    for finding in record.findings:
        if finding.ruling not in rules.rulings:
            return False
        if finding.ruling in ("real", "minor"):
            if finding.nature not in rules.natures or finding.cause_class not in rules.cause_classes:
                return False
        elif finding.nature is not None or finding.cause_class is not None:
            return False
    return True


def load_records(root: Path, rules: Rules) -> list[AuditRecord]:
    """Every record in the folder, validated; an absent folder reads as no records."""
    records = []
    for path in sorted((root / rules.records_dir).glob("*")):
        try:
            record = AuditRecord.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (OSError, yaml.YAMLError, ValueError):
            record = None
        if record is None or not _consistent(record, path.name, rules):
            raise SampleError(f"record_invalid {rules.records_dir}/{path.name}")
        records.append(record)
    return records


def _batch(records: list[AuditRecord], start: str, rules: Rules) -> list[AuditRecord]:
    batch = [r for r in records if r.batch_start == start]
    if len(batch) > rules.size:
        raise SampleError("batch_over_size")
    return batch


def _is_miss(record: AuditRecord) -> bool:
    return any(f.ruling == "real" for f in record.findings)


def outcome(batch: list[AuditRecord], rules: Rules) -> str:
    if rules.pause is not None and sum(map(_is_miss, batch)) >= rules.pause:
        return "paused"
    return "owner_choice" if len(batch) >= rules.size else "running"


def stratum(plan_text: str, sidecar: bool) -> str | None:
    """higher or small; None when the plan does not parse or lacks scope or verification_tier."""
    try:
        plan = yaml.safe_load(plan_text)
    except (yaml.YAMLError, ValueError):
        return None
    if not isinstance(plan, dict) or not isinstance(plan.get("scope"), list) or not plan.get("verification_tier"):
        return None
    large = len(plan["scope"]) >= LARGE_SCOPE or plan["verification_tier"] == "V3"
    return "higher" if large or plan.get("amends") or plan.get("introduces") or sidecar else "small"


def picks(sha: str, k: int) -> bool:
    return int.from_bytes(hashlib.sha256(sha.encode("utf-8")).digest(), "big") % k == 0


def _resolve(git: registration.Git, rev: str) -> str:
    out = git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}")
    if not out:
        raise SampleError("rev_unresolved")
    return out.strip()


def _registered(git: registration.Git, rev: str, rules: Rules) -> str:
    start = _resolve(git, rev)
    if start not in rules.starts:
        raise SampleError(f"start_unregistered {start}")
    return start


def plan_merges(git: registration.Git, start: str, until: str) -> list[tuple[str, list[str]]]:
    """(sha, added or modified plan files) of the first-parent commits in start..until that touch only the plans folder."""
    plans_dir = role_rel("plans")
    out = git(
        "log",
        "--first-parent",
        "--reverse",
        "--full-diff",
        "--no-renames",
        "--name-status",
        "--format=%x00%H",
        f"{start}..{until}",
        "--",
        plans_dir,
    )
    if out is None:
        raise SampleError("git_log_failed")
    merges = []
    for block in out.split("\0")[1:]:
        sha, *lines = block.split("\n")
        changes = [line.split("\t", 1) for line in lines if line]
        if any(not path.startswith(plans_dir) for _, path in changes):
            continue
        plans = [path for status, path in changes if status in ("A", "M") and _plan_slug(path)]
        if plans:
            merges.append((sha, plans))
    return merges


def pick(root: Path, start_rev: str, until_rev: str, exclude: list[str]) -> list[dict[str, Any]]:
    rules = load_rules(root)
    records = load_records(root, rules)
    git = registration.make_git(root)
    registration.ensure_full_history(git)
    start, until = _registered(git, start_rev, rules), _resolve(git, until_rev)
    if git("merge-base", "--is-ancestor", start, until) is None:
        raise SampleError("start_not_ancestor")
    batch = _batch(records, start, rules)

    merged: Counter[str] = Counter()
    picked: Counter[str] = Counter()
    multi_plan = 0
    rows: list[dict[str, str]] = []
    for sha, plans in plan_merges(git, start, until):
        if len(plans) > 1:
            multi_plan += 1
            continue
        slug = _plan_slug(plans[0])
        text = registration.show(git, sha, plans[0])
        sidecar = registration.show(git, sha, f"{role_rel('plans')}approved/{slug}.yaml") is not None
        level = stratum(text, sidecar) if text is not None else None
        if level is None:
            raise SampleError(f"plan_unparseable {sha}")
        merged[level] += 1
        if picks(sha, rules.k[level]):
            picked[level] += 1
            rows.append({"merge_sha": sha, "plan": plans[0], "stratum": level})

    excluded = {_resolve(git, rev) for rev in exclude}
    if excluded - {row["merge_sha"] for row in rows}:
        raise SampleError("excluded_not_a_pick")
    audited = {r.merge_sha: r for r in batch}
    state_of_batch = outcome(batch, rules)
    free = rules.size - len(batch) if state_of_batch == "running" else 0
    # An audited plan file counts wherever it sits, so a dropped --exclude never offers it a second time.
    seen = {r.plan for r in batch}
    new_only = rules.starts[start] == "new"
    for row in rows:
        sha = row["merge_sha"]
        if new_only and registration.show(git, start, row["plan"]) is not None:
            row["state"] = "older_plan"
            continue
        if sha in audited:
            row["state"] = "audited"
        elif sha in excluded:
            row["state"] = "excluded"
        elif row["plan"] in seen:
            row["state"] = "repeat_plan"
        else:
            row["state"] = "next" if free > 0 else "held"
            free -= 1
        if sha not in excluded:
            seen.add(row["plan"])

    strata_of = {row["merge_sha"]: row["stratum"] for row in rows if row["state"] != "older_plan"}
    summary = {
        "merged": {s: merged[s] for s in STRATA},
        "picked": {s: picked[s] for s in STRATA},
        "multi_plan": multi_plan,
        "audits_left": rules.size - len(batch),
        "outcome": state_of_batch,
        "unmatched_records": sorted(sha for sha, r in audited.items() if strata_of.get(sha) != r.stratum),
    }
    return [*rows, summary]


def tally(root: Path, start_rev: str) -> dict[str, Any]:
    rules = load_rules(root)
    records = load_records(root, rules)
    start = _registered(registration.make_git(root), start_rev, rules)
    batch = _batch(records, start, rules)
    misses = [r for r in batch if _is_miss(r)]
    first_real = [next(f for f in r.findings if f.ruling == "real") for r in misses]
    by_stratum: Counter[str] = Counter(r.stratum for r in batch)
    return {
        "audits": len(batch),
        "by_stratum": {s: by_stratum[s] for s in STRATA},
        "misses": len(misses),
        "misses_by_nature": Counter(f.nature for f in first_real),
        "misses_by_cause_class": Counter(f.cause_class for f in first_real),
        "self_consistency_misses": sum(any(f.ruling == "real" and f.self_consistency for f in r.findings) for r in misses),
        "plans_with_only_lesser_rulings": sum(bool(r.findings) and not _is_miss(r) for r in batch),
        "critic_turn_warned": sum(r.critic_turn_warned is True for r in batch),
        "critic_turn_unknown": sum(r.critic_turn_warned is None for r in batch),
        "other_batches": len(records) - len(batch),
        "outcome": outcome(batch, rules),
    }


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plan_critic_sample", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    picker = commands.add_parser("pick")
    picker.add_argument("--start", required=True)
    picker.add_argument("--until", default=registration.REF)
    picker.add_argument("--exclude", nargs="+", action="extend", default=[])
    commands.add_parser("tally").add_argument("--start", required=True)
    args = parser.parse_args(argv)
    root = root or roots.current().project_root
    try:
        if args.command == "pick":
            lines = pick(root, args.start, args.until, args.exclude)
        else:
            lines = [tally(root, args.start)]
    except (SampleError, registration.GitError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    for line in lines:
        print(json.dumps(line))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
