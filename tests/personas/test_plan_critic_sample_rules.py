"""The plan_critic after-merge sample (rec-6278): the registered rules, the picks and the batch outcome."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import plan_critic_sample as sample
from scripts.personas.dual_run import registration

ROOT = Path(__file__).resolve().parents[2]
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
RECORDS = "audits/dual-run/plan_critic_sample"
START = "a" * 40
MISS = {"ruling": "real", "nature": "intent", "cause_class": "plan_conformance", "self_consistency": False}
FIRST_START = "c195511f68908d5e0dc33070b0609f0b0a1a6871"  # pragma: allowlist secret
BREAK_STEP = "ce895937f0a9acb3f5719650df428e4a7a043bcb"  # pragma: allowlist secret
GIT_ENV = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def rules_of(root: Path, **batch: Any) -> None:
    doc = yaml.safe_load(REG_TEXT)
    doc["samples"]["plan_critic"]["batch"].update(batch)
    path = root / registration.PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def record(sha: str, findings: list[dict[str, Any]] | None = None, **over: Any) -> dict[str, Any]:
    findings = findings or []
    return {
        "merge_sha": sha,
        "plan": f"docs/plans/PLAN-{sha[:6]}.yaml",
        "stratum": "higher",
        "batch_start": START,
        "audit_verdict": "REVISE" if findings else "PROCEED",
        "critic_turn_warned": False,
        "audit_run_ref": "session:audit-1",
        "judge_run_ref": "session:judge-1" if findings else None,
        "findings": findings,
        "audited_on": "2026-12-30",
        "registration_sha256": "f" * 64,
        **over,
    }


def save(root: Path, body: dict[str, Any], name: str | None = None) -> Path:
    path = root / RECORDS / (name or f"{body['merge_sha'][:12]}.yaml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(body), encoding="utf-8")
    return path


def sha_of(number: int) -> str:
    return f"{number:012x}" + "0" * 28


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *GIT_ENV, *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True)
    return done.stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, body in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(body, encoding="utf-8")
    git(repo, "add", "-A", *files)
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def plan_text(rows: int = 1, tier: str = "V2", **over: Any) -> str:
    return yaml.safe_dump({"scope": [{"file": f"f{i}"} for i in range(rows)], "verification_tier": tier, **over})


def new_repo(tmp_path: Path, plans: str = "all", **batch: int | None) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet", "-b", "main")
    base = commit(repo, {"README.md": "base", "docs/plans/PLAN-older.yaml": plan_text()}, "base")
    rules_of(repo, starts=[{"sha": base, "plans": plans}], **batch)
    return repo, base


def run(capsys: pytest.CaptureFixture[str], root: Path, *argv: str) -> tuple[int, list[dict[str, Any]], str]:
    code = sample.main(list(argv), root=root)
    out = capsys.readouterr()
    return code, [json.loads(line) for line in out.out.splitlines()], out.err.strip()


def test_sample_has_warned_rule_review_and_stop_rules() -> None:
    row = yaml.safe_load(REG_TEXT)["samples"]["plan_critic"]
    assert row["strata"]["higher"].startswith("the plan at the merge sha lists 12 or more scope rows, or verification_tier V3")
    assert row["strata"]["small"] == "every other plan" and row["k"] == {"higher": 3, "small": 10}
    for phrase in (
        "first-parent merge",
        "no path outside docs/plans/",
        "multi_plan",
        "UTF-8, no newline",
        "nothing else picks",
    ):
        assert phrase in row["selection"], phrase
    batch = row["batch"]
    assert (batch["size"], batch["pause_at_misses"]) == (30, None)
    assert "never when it is null" in batch["outcomes"]["paused"]
    assert "each miss routed" in batch["outcomes"]["owner_choice"]
    assert "blocking finding the judge rules real" in batch["miss"]
    assert set(batch["outcomes"]) == {"running", "paused", "owner_choice"}
    assert "T4.29 c6" in batch["outcomes"]["owner_choice"] and "none before" in batch["report"]
    assert "critic_turn_warned" in row["turn_warning"] and "a warning alone picks no plan" in row["turn_warning"]
    assert "re-read at each batch's report" in row["refit"]
    assert "never by a timer" in row["starter"] and "shuffled order" in row["judge"]
    assert "before the batch start is excluded" in row["run_protocol"]
    assert row["records"]["ruling"] == ["real", "minor", "not_real", "cannot_tell"]
    assert row["records"]["nature"] == ["intent", "mechanics"]
    assert row["records"]["fields"] == list(sample.AuditRecord.model_fields)
    rules = sample.load_rules(ROOT)
    assert rules.records_dir == RECORDS and "cite_gap" in rules.cause_classes


def test_second_batch_starts_after_the_break_step() -> None:
    row = yaml.safe_load(REG_TEXT)["samples"]["plan_critic"]
    assert sample.load_rules(ROOT).starts == {FIRST_START: "all", BREAK_STEP: "new"}
    batch = row["batch"]
    for phrase in ("older_plan", "whose first commit does not descend from the start"):
        assert phrase in batch["new_plans"], phrase
    for phrase in (
        "5 misses or fewer in 30",
        "6 or more as no difference shown",
        "Neither reading credits or faults",
        "shuffled and without batch or date",
    ):
        assert phrase in batch["report"], phrase
    assert "keeps the first one's auditor and judge models" in row["run_protocol"]
    first = [r for r in sample.load_records(ROOT, sample.load_rules(ROOT)) if r.batch_start == FIRST_START]
    assert (len(first), sum(map(sample._is_miss, first))) == (30, 12)


def test_new_only_start_skips_plans_already_on_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, base = new_repo(tmp_path, plans="new")
    doc = yaml.safe_load((repo / registration.PATH).read_text(encoding="utf-8"))
    doc["samples"]["plan_critic"]["k"] = {"higher": 1, "small": 1}
    (repo / registration.PATH).write_text(yaml.safe_dump(doc), encoding="utf-8")
    older = commit(repo, {"docs/plans/PLAN-older.yaml": plan_text(2)}, "amend an older plan")
    new = commit(repo, {"docs/plans/PLAN-new.yaml": plan_text()}, "new plan")
    again = commit(repo, {"docs/plans/PLAN-new.yaml": plan_text(2)}, "amend the new plan")
    argv = ["pick", "--start", base, "--until", "main"]
    code, lines, err = run(capsys, repo, *argv)
    assert code == 0, err
    states = [(r["merge_sha"], r["state"]) for r in lines[:-1]]
    assert states == [(older, "older_plan"), (new, "next"), (again, "repeat_plan")]

    save(repo, record(older, plan="docs/plans/PLAN-older.yaml", stratum="small", batch_start=base))
    code, lines, _ = run(capsys, repo, *argv)
    assert code == 0 and lines[0]["state"] == "older_plan" and lines[-1]["unmatched_records"] == [older]

    rules_of(repo, starts=[{"sha": base, "plans": "all"}])
    doc = yaml.safe_load((repo / registration.PATH).read_text(encoding="utf-8"))
    doc["samples"]["plan_critic"]["k"] = {"higher": 1, "small": 1}
    (repo / registration.PATH).write_text(yaml.safe_dump(doc), encoding="utf-8")
    code, lines, _ = run(capsys, repo, *argv)
    assert code == 0 and lines[0]["state"] == "audited"


@pytest.mark.parametrize(
    "audits,misses,pause,expected",
    [
        (0, 0, 3, "running"),
        (29, 2, 3, "running"),
        (30, 2, 3, "owner_choice"),
        (3, 3, 3, "paused"),
        (30, 3, 3, "paused"),
        (29, 29, None, "running"),
        (30, 30, None, "owner_choice"),
    ],
)
def test_tally_outcome_at_each_boundary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], audits: int, misses: int, pause: int | None, expected: str
) -> None:
    repo, base = new_repo(tmp_path, pause_at_misses=pause)
    lesser = [
        {**MISS, "ruling": "minor"},
        {"ruling": "cannot_tell", "nature": None, "cause_class": None, "self_consistency": True},
    ]
    for number in range(audits):
        second = {**MISS, "nature": "mechanics", "cause_class": "test_gap", "self_consistency": True}
        findings = [*lesser, MISS, second] if number < misses else lesser
        warned = [True, None, False][number % 3]
        save(repo, record(sha_of(number), findings, batch_start=base, critic_turn_warned=warned))
    save(repo, record(sha_of(99), [MISS]))
    code, lines, _ = run(capsys, repo, "tally", "--start", base)
    assert code == 0 and len(lines) == 1
    got = lines[0]
    assert (got["audits"], got["misses"], got["outcome"], got["other_batches"]) == (audits, misses, expected, 1)
    assert got["by_stratum"] == {"higher": audits, "small": 0}
    assert got["misses_by_nature"] == ({"intent": misses} if misses else {})
    assert got["misses_by_cause_class"] == ({"plan_conformance": misses} if misses else {})
    assert got["self_consistency_misses"] == misses and got["plans_with_only_lesser_rulings"] == audits - misses
    assert got["critic_turn_warned"] == len(range(0, audits, 3)) and got["critic_turn_unknown"] == len(range(1, audits, 3))


@pytest.mark.parametrize(
    "sha,higher,small",
    [
        ("473ede2e4a86116f1f0582a77a496bce224f6d03", 0, 2),  # pragma: allowlist secret
        ("5ea1f06b1d0cf975712d1de4e73bf4293f7627e3", 2, 0),  # pragma: allowlist secret
        ("93b04c58d3654884e542d49c8c2e76ac2324e806", 2, 0),  # pragma: allowlist secret
        ("a9fdd013b79d99f6ad1b8723ce027e0ec87f37f9", 1, 6),  # pragma: allowlist secret
    ],
)
def test_hash_vectors(sha: str, higher: int, small: int) -> None:
    number = int(hashlib.sha256(sha.encode()).hexdigest(), 16)
    assert (number % 3, number % 10) == (higher, small)
    assert sample.picks(sha, 3) == (higher == 0) and sample.picks(sha, 10) == (small == 0)


def test_stratum_cases() -> None:
    assert sample.stratum(plan_text(11, amends=[], introduces=[]), False) == "small"
    for higher in (plan_text(12), plan_text(tier="V3"), plan_text(amends=["x"]), plan_text(introduces=["x"])):
        assert sample.stratum(higher, False) == "higher", higher
    assert sample.stratum(plan_text(), True) == "higher"
    for bad in ("a: [", "- a", "verification_tier: V2", "scope: []", "scope: x\nverification_tier: V2", "on: 2026-02-30"):
        assert sample.stratum(bad, False) is None, bad


def test_pick_states_over_a_git_history(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = new_repo(tmp_path, size=3)
    doc = yaml.safe_load((repo / registration.PATH).read_text(encoding="utf-8"))
    doc["samples"]["plan_critic"]["k"] = {"higher": 1, "small": 1}
    (repo / registration.PATH).write_text(yaml.safe_dump(doc), encoding="utf-8")
    plan = "docs/plans/PLAN-{}.yaml".format

    first = commit(repo, {plan("a"): plan_text()}, "plan a")
    commit(repo, {plan("a"): plan_text(2), "src.py": "x"}, "build that flips its plan")
    commit(repo, {plan("z"): plan_text(), "other.md": "x"}, "plan and another path")
    commit(repo, {"docs/plans/proof/a.yaml": "x: 1"}, "proof only")
    commit(repo, {plan("b"): plan_text(), plan("c"): plan_text()}, "two plans")
    amended = commit(repo, {plan("a"): plan_text(3)}, "amend a")
    sidecar = commit(repo, {plan("d"): plan_text(), "docs/plans/approved/d.yaml": "x: 1"}, "plan d")
    dropped = commit(repo, {plan("e"): plan_text()}, "plan e")
    third = commit(repo, {plan("f"): plan_text(tier="V3")}, "plan f")
    fourth = commit(repo, {plan("g"): plan_text()}, "plan g")

    argv = ["pick", "--start", base, "--until", "main", "--exclude", dropped]
    code, lines, err = run(capsys, repo, *argv)
    assert code == 0, err
    rows, summary = lines[:-1], lines[-1]
    assert [(r["merge_sha"], r["state"]) for r in rows] == [
        (first, "next"),
        (amended, "repeat_plan"),
        (sidecar, "next"),
        (dropped, "excluded"),
        (third, "next"),
        (fourth, "held"),
    ]
    assert rows[0] == {"merge_sha": first, "plan": plan("a"), "stratum": "small", "state": "next"}
    assert summary == {
        "merged": {"higher": 2, "small": 4},
        "picked": {"higher": 2, "small": 4},
        "multi_plan": 1,
        "audits_left": 3,
        "outcome": "running",
        "unmatched_records": [],
    }

    save(repo, record(amended, plan=plan("a"), stratum="small", batch_start=base))
    save(repo, record(sha_of(7), batch_start=base))
    save(repo, record(sha_of(8)))
    git(repo, "update-ref", "refs/remotes/origin/main", "main")
    monkeypatch.setattr(sample.roots, "current", lambda: type("P", (), {"project_root": repo})())
    assert sample.main(["pick", "--start", base, "--exclude", dropped]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    states = [r["state"] for r in lines[:-1]]
    assert states == ["repeat_plan", "audited", "next", "excluded", "held", "held"]
    assert lines[-1]["audits_left"] == 1 and lines[-1]["unmatched_records"] == [sha_of(7)]

    save(repo, record(sha_of(9), [MISS], batch_start=base))
    code, lines, _ = run(capsys, repo, *argv)
    assert code == 0 and lines[-1]["outcome"] == "owner_choice"
    assert "next" not in [r.get("state") for r in lines]


def test_record_rules(tmp_path: Path) -> None:
    rules_of(tmp_path)
    rules = sample.load_rules(tmp_path)
    assert sample.load_records(tmp_path, rules) == []
    none = {"nature": None, "cause_class": None, "self_consistency": False}
    findings = [MISS, {**MISS, "ruling": "minor"}, {"ruling": "not_real", **none}, {"ruling": "cannot_tell", **none}]
    good = record(sha_of(1), findings, critic_turn_warned=None)
    path = save(tmp_path, good)
    assert [r.merge_sha for r in sample.load_records(tmp_path, rules)] == [sha_of(1)]
    path.unlink()

    bad = [
        {**good, "note": "free text"},
        {**good, "merge_sha": "abc"},
        {**good, "batch_start": "main"},
        {**good, "plan": "docs/x.yaml"},
        {**good, "stratum": "large"},
        {**good, "audit_verdict": "PASS"},
        {**good, "critic_turn_warned": "yes"},
        {**good, "audit_run_ref": "a free text value"},
        {**good, "audit_run_ref": ""},
        {**good, "judge_run_ref": "the judge agreed"},
        {**good, "judge_run_ref": None},
        {**good, "audit_verdict": "PROCEED"},
        {**record(sha_of(1)), "audit_verdict": "REVISE"},
        {**record(sha_of(1)), "judge_run_ref": "j"},
        {**good, "findings": [{**MISS, "ruling": "maybe"}]},
        {**good, "findings": [{**MISS, "nature": "style"}]},
        {**good, "findings": [{**MISS, "cause_class": None}]},
        {**good, "findings": [{**MISS, "ruling": "not_real"}]},
        {**good, "findings": [{**MISS, "self_consistency": 1}]},
        {**good, "registration_sha256": "x"},
    ]
    for body in bad:
        path = save(tmp_path, body, name=f"{sha_of(1)[:12]}.yaml")
        with pytest.raises(sample.SampleError, match=f"record_invalid {RECORDS}/{path.name}"):
            sample.load_records(tmp_path, rules)
    path.unlink()
    for name, text in (("other.yaml", yaml.safe_dump(good)), ("broken.yaml", "a: ["), ("date.yaml", "audited_on: 2026-02-30")):
        stray = tmp_path / RECORDS / name
        stray.write_text(text, encoding="utf-8")
        with pytest.raises(sample.SampleError, match=name):
            sample.load_records(tmp_path, rules)
        stray.unlink()


def test_refusals(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, base = new_repo(tmp_path, size=1)
    head = commit(repo, {"docs/plans/PLAN-a.yaml": plan_text()}, "plan a")
    side = git(repo, "commit-tree", f"{base}^{{tree}}", "-m", "unrelated")

    def refused(root: Path, *argv: str) -> str:
        code, lines, err = run(capsys, root, *argv)
        assert code == 1 and not lines
        return err.removeprefix("refused: ")

    pick = ["pick", "--start", base, "--until", "main"]
    assert refused(repo, "pick", "--start", "nope", "--until", "main") == "rev_unresolved"
    rules_of(repo, size=1, starts=[{"sha": sha, "plans": "all"} for sha in (base, side)])
    assert refused(repo, "pick", "--start", side, "--until", "main") == "start_not_ancestor"
    assert refused(repo, *pick, "--exclude", base) == "excluded_not_a_pick"
    for argv in (["pick", "--start", head, "--until", "main"], ["tally", "--start", head]):
        assert refused(repo, *argv) == f"start_unregistered {head}"

    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "--quiet", "--depth", "1", repo.as_uri(), str(shallow))
    rules_of(shallow, starts=[{"sha": base, "plans": "all"}])
    assert refused(shallow, *pick) == "shallow_clone"

    paths = [save(repo, record(sha_of(n), batch_start=base)) for n in (1, 2)]
    for argv in (pick, ["tally", "--start", base]):
        assert refused(repo, *argv) == "batch_over_size"
    paths[1].write_text("a: 1", encoding="utf-8")
    for argv in (pick, ["tally", "--start", base]):
        assert refused(repo, *argv) == f"record_invalid {RECORDS}/{paths[1].name}"
    for path in paths:
        path.unlink()

    broken = commit(repo, {"docs/plans/PLAN-b.yaml": "scope: ["}, "broken plan")
    assert refused(repo, *pick) == f"plan_unparseable {broken}"
    assert head != broken

    with pytest.raises(sample.SampleError, match="git_log_failed"):
        sample.plan_merges(lambda *args: None, base, head)

    pauses = ("many", 0, True, 1.5)
    row = {"sha": base, "plans": "all"}
    starts = (None, [{"sha": base}], [{**row, "sha": base[:12]}], [{**row, "plans": "some"}], [row, {**row, "plans": "new"}])
    for batch in ({"size": 0}, *({"pause_at_misses": value} for value in pauses), *({"starts": value} for value in starts)):
        rules_of(repo, **batch)
        for argv in (pick, ["tally", "--start", base]):
            assert refused(repo, *argv) == "registration_invalid"
    doc = yaml.safe_load(REG_TEXT)
    del doc["samples"]["plan_critic"]["batch"]["pause_at_misses"]
    (repo / registration.PATH).write_text(yaml.safe_dump(doc), encoding="utf-8")
    for argv in (pick, ["tally", "--start", base]):
        assert refused(repo, *argv) == "registration_invalid"
    (repo / registration.PATH).write_text("samples: {}", encoding="utf-8")
    assert refused(repo, *pick) == "registration_invalid"
