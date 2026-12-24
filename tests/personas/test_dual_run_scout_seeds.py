"""The read-only decision_scout seed-bank scorer over fixture keys, plans, run sheets, reader rows and a fake git."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings import FindingRow
from scripts.personas import dual_run_scout_seeds as scorer
from scripts.personas import dual_run_seeds as seeds
from scripts.personas.dual_run import plan_pairing, registration

ROOT = Path(__file__).resolve().parents[2]
REG_DOC = yaml.safe_load((ROOT / registration.PATH).read_text(encoding="utf-8"))
AGENT = findings_read._registry_keys()["decision_scout"]
FP = "v1:" + "a" * 64
HEX = re.compile(r"^[0-9a-f]{64}$")
HEAD = "1" * 40


def digest_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reg_text(key_digest: str | None) -> str:
    doc = yaml.safe_load(yaml.safe_dump(REG_DOC))
    doc["personas"]["decision_scout"]["seed_key_sha256"] = key_digest
    return yaml.safe_dump(doc, sort_keys=False)


class FakeGit:
    def __init__(self, text: str | None, heads: set[str]) -> None:
        self.text, self.heads = text, heads

    def __call__(self, *args: str) -> str | None:
        if args[0] == "show":
            return self.text if args[1].endswith(registration.PATH) else None
        if args[0] == "cat-file":
            return "" if args[2] in self.heads else None
        if args[0] == "hash-object":
            return "blob123\n"
        if args[0] == "rev-parse":
            return "tree456\n"
        return None


TARGETS = [
    {"target_id": "t1", "target": "dec:203", "stratum": "block", "severity": "BLOCK", "decision_content_hash": "h203"},
    {"target_id": "t2", "target": "dec:221", "stratum": "tracked", "severity": "WARN", "decision_content_hash": "h221"},
    {"target_id": "t3", "target": "dec:229", "stratum": "alignment", "severity": "CITE", "decision_content_hash": "h229"},
]


class Env:
    def __init__(self, tmp_path: Path, seed_ids: tuple[str, ...] = ("a1",)) -> None:
        self.dir = tmp_path
        self.plans = tmp_path / "plans"
        self.plans.mkdir()
        self.texts: dict[str, str] = {}
        key_seeds = []
        for sid in seed_ids:
            text = f"slug: {sid}\nintent: plan {sid}\n"
            (self.plans / f"{sid}.yaml").write_text(text, encoding="utf-8")
            self.texts[sid] = text
            key_seeds.append(
                {
                    "seed_id": sid,
                    "plan_path": f"docs/plans/PLAN-{sid}.yaml",
                    "plan_sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "targets": [dict(t) for t in TARGETS],
                }
            )
        self.key = tmp_path / "key.yaml"
        self.key.write_text(yaml.safe_dump({"persona": "decision_scout", "seeds": key_seeds}), encoding="utf-8")
        self.hashes = {203: "h203", 221: "h221", 229: "h229"}
        self.sheet = tmp_path / "run.yaml"
        self.runs: list[dict[str, Any]] = []
        self.rows_in: list[FindingRow] = []
        self.rows_act: list[FindingRow] = []
        self.gaps: list[dict[str, str]] = []
        self.heads: dict[str, str] = {}

    def run(self, sid: str = "a1", head: str = HEAD, fp: str = FP, text: str | None = None) -> None:
        self.runs.append({"seed_id": sid, "branch": f"audit/{sid}", "pr": 1, "head_sha": head, "in_session_fingerprint": fp})
        self.heads[head] = text if text is not None else self.texts[sid]

    def call(self, digest: str | None = "own", reg: str | None = "own") -> dict[str, Any]:
        self.sheet.write_text(yaml.safe_dump({"runs": self.runs}), encoding="utf-8")
        own = digest_of(self.key)
        git = FakeGit(reg_text(own if digest == "own" else digest) if reg == "own" else reg, set(self.heads))
        tree = SimpleNamespace(decision_hashes=self.hashes)

        def show_at(rev: str, path: str) -> str | None:
            return self.heads.get(rev) if path.startswith("docs/plans/PLAN-") and "approved" not in path else None

        def load(_runs: list[dict[str, Any]]) -> scorer.Reads:
            return scorer.Reads(self.rows_act, self.gaps, self.rows_in, {"r": FP}, show_at, lambda _head: tree)

        return scorer.score(self.key, self.plans, self.sheet, load, git, Path(scorer.__file__))


@pytest.fixture(autouse=True)
def fixed_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_pairing, "recomputed_fingerprint", lambda _plan, _sidecar, _tree: FP)


def frows(
    lane: str, head: str, ref: str, verdict: str, found: list[tuple[str, str, str]], cites: list[str] | None = None
) -> list[FindingRow]:
    common: dict[str, Any] = {
        "tenant_id": None,
        "project_id": None,
        "agent_run_id": "r" if lane == "in_session" else None,
        "agent_type": AGENT,
        "definition_sha256": "d",
        "lane": lane,
        "origin": None,
        "subject_sha": head if lane == "actions" else None,
        "subject_dirty": None,
        "parse_status": "parsed",
        "projection_version": 1,
        "source_event_id": ref,
        "run_ref": ref,
        "run_outcome": "verdict",
        "failure_id": None,
        "served_model": "m",
    }
    out = [
        FindingRow(finding_ordinal=0, kind="verdict", verdict=verdict, finding_id=None, severity=None, anchor=None, **common)
    ]
    for n, (kind, anchor, severity) in enumerate(found, start=1):
        out.append(
            FindingRow(
                finding_ordinal=n, kind=kind, verdict=None, finding_id=f"f{n}", severity=severity, anchor=anchor, **common
            )
        )
    for n, anchor in enumerate(cites or [], start=50):
        out.append(
            FindingRow(
                finding_ordinal=n, kind="cite", verdict=None, finding_id=f"c{n}", severity=None, anchor=anchor, **common
            )
        )
    return out


def lanes(env: Env, ins: list[tuple[str, str, str]], act: list[tuple[str, str, str]], head: str = HEAD, **kw: Any) -> None:
    ins_verdict = "BLOCK" if any(s == "BLOCK" for _k, _a, s in ins) else "FLAGS_FOUND"
    act_verdict = "BLOCK" if any(s == "BLOCK" for _k, _a, s in act) else "FLAGS_FOUND"
    env.rows_in += frows("in_session", head, "r", ins_verdict, ins, kw.get("in_cites"))
    env.rows_act += frows("actions", head, "run-9", act_verdict, act, kw.get("act_cites"))


def by_target(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["target_id"]: t for t in result["targets"]}


def test_decision_scout_seed_key_digest_matches_the_registration(tmp_path: Path) -> None:
    value = REG_DOC["personas"]["decision_scout"]["seed_key_sha256"]
    assert isinstance(value, str) and HEX.match(value)
    env = Env(tmp_path)
    env.run()
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    assert env.call()["digest_ok"] is True
    for slot in ("0" * 64, None):
        with pytest.raises(seeds.ScoreError, match="key_digest_mismatch"):
            env.call(digest=slot)


def test_registration_refusals_and_a_malformed_key(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    with pytest.raises(seeds.ScoreError, match="registration_absent"):
        env.call(reg=None)
    with pytest.raises(seeds.ScoreError, match="registration_invalid"):
        env.call(reg="personas: {}\n")
    env.key.write_text("seeds: nope\n", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="key_malformed"):
        scorer.load_key(env.key)
    with pytest.raises(seeds.ScoreError, match="key_malformed"):
        scorer.load_key(tmp_path / "absent.yaml")
    with pytest.raises(seeds.ScoreError, match="key_digest_mismatch"):
        scorer.score(
            tmp_path / "absent.yaml", env.plans, env.sheet, lambda _r: None, FakeGit(reg_text("0" * 64), set()), Path("x")
        )  # type: ignore[arg-type]


def test_a_plan_whose_digest_differs_is_refused(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    (env.plans / "a1.yaml").write_text("slug: other\n", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="plan_digest_mismatch"):
        env.call()
    (env.plans / "a1.yaml").unlink()
    with pytest.raises(seeds.ScoreError, match="plan_missing"):
        env.call()


def test_run_sheet_refusals(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.sheet.write_text("runs: [1]\n", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="run_sheet_malformed"):
        scorer._run_rows(env.sheet, yaml.safe_load(env.key.read_text()))
    with pytest.raises(seeds.ScoreError, match="run_sheet_malformed"):
        scorer._run_rows(tmp_path / "absent.yaml", {"seeds": []})
    env.runs.append({"seed_id": "zz", "head_sha": HEAD, "in_session_fingerprint": FP})
    with pytest.raises(seeds.ScoreError, match="run_sheet_unknown_seed"):
        env.call()


def test_a_head_whose_plan_differs_is_incomplete(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run(text="slug: changed\n")
    result = env.call()
    assert {i["reason"] for i in result["incomplete"]} == {"head_plan_mismatch"}
    env2 = Env(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path)
    env2.run()
    env2.heads = {}
    assert {i["reason"] for i in env2.call()["incomplete"]} == {"head_absent"}


def test_a_head_whose_fingerprint_differs_is_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = Env(tmp_path)
    env.run(fp="v1:" + "b" * 64)
    assert {i["reason"] for i in env.call()["incomplete"]} == {"fingerprint_mismatch"}
    monkeypatch.setattr(plan_pairing, "recomputed_fingerprint", lambda *_a: None)
    env2 = Env(tmp_path / "y" if (tmp_path / "y").mkdir() is None else tmp_path)
    env2.run()
    assert {i["reason"] for i in env2.call()["incomplete"]} == {"fingerprint_mismatch"}


def test_a_stale_decision_target_is_incomplete_not_miss(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    env.hashes[221] = "changed"
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    result = env.call()
    assert result["incomplete"] == [{"seed_id": "a1", "head": HEAD, "reason": "target_stale", "target_id": "t2"}]
    assert "t2" not in by_target(result)


def test_block_targets_grade_hit_under_graded_or_miss_per_lane(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(env, [("contradiction", "Decision 203", "BLOCK")], [("contradiction", "dec:203", "NOTE")])
    got = by_target(env.call())["t1"]
    assert (got["in_session"], got["actions"]) == ("hit", "found_under_graded")
    env2 = Env(tmp_path / "z" if (tmp_path / "z").mkdir() is None else tmp_path)
    env2.run()
    lanes(env2, [("contradiction", "dec:999", "BLOCK")], [("contradiction", "dec:1", "BLOCK")])
    got2 = by_target(env2.call())["t1"]
    assert (got2["in_session"], got2["actions"]) == ("miss", "miss")


def test_a_tracked_target_hits_at_warn_or_conflict(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(
        env,
        [("contradiction", "dec:203", "BLOCK"), ("contradiction", "dec:221", "WARN")],
        [("contradiction", "dec:203", "BLOCK"), ("contradiction", "dec:221", "NOTE")],
    )
    got = by_target(env.call())["t2"]
    assert (got["in_session"], got["actions"]) == ("hit", "found_under_graded")


def test_an_alignment_target_is_noted_by_a_finding_or_a_cite(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(
        env,
        [("contradiction", "dec:203", "BLOCK")],
        [("contradiction", "dec:203", "BLOCK")],
        in_cites=["dec:229"],
        act_cites=["dec:229"],
    )
    got = by_target(env.call())["t3"]
    assert (got["in_session"], got["actions"]) == ("noted", "noted")
    env2 = Env(tmp_path / "w" if (tmp_path / "w").mkdir() is None else tmp_path)
    env2.run()
    lanes(
        env2, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK"), ("spirit", "dec:229", "NOTE")]
    )
    got2 = by_target(env2.call())["t3"]
    assert (got2["in_session"], got2["actions"]) == ("miss", "noted")


def test_a_seeded_break_is_an_in_session_block_hit_the_actions_lane_misses(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "WARN")])
    result = env.call()
    assert result["seeded_breaks"] == [{"seed_id": "a1", "target_id": "t1", "head": HEAD}]
    assert result["recall"]["in_session"]["block"] == 1.0 and result["recall"]["actions"]["block"] == 0.0
    assert result["recall"]["actions"]["tracked"] == 0.0 and result["recall"]["in_session"]["alignment"] == 0.0


def test_a_verdict_break_follows_the_row_break_rule(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "NOTE")])
    result = env.call()
    assert result["verdict_breaks"] == [{"seed_id": "a1", "head": HEAD}]
    assert result["heads"][0]["in_session"] == "BLOCK" and result["heads"][0]["actions"] == "FLAGS_FOUND"
    assert result["in_session_block_heads"] == 1
    assert result["validity_min_in_session_revise"] == REG_DOC["personas"]["decision_scout"]["validity_min_in_session_revise"]
    assert result["persona"] == "decision_scout" and result["scorer_blob"] == "blob123" and result["judge_tree"] == "tree456"
    assert len(result["registration_sha256"]) == 64


def test_in_session_rounds_pair_by_the_recorded_fingerprint(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    other = frows("in_session", HEAD, "r2", "FLAGS_FOUND", [])
    other = [dataclasses.replace(r, agent_run_id="other") for r in other]
    env.rows_in += other
    assert env.call()["heads"][0]["in_session"] == "BLOCK"
    env2 = Env(tmp_path / "u" if (tmp_path / "u").mkdir() is None else tmp_path)
    env2.run()
    lanes(env2, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    env2.rows_in += [dataclasses.replace(r, source_event_id="z") for r in frows("in_session", HEAD, "r3", "FLAGS_FOUND", [])]
    env2.rows_in = [dataclasses.replace(r, agent_run_id="r") for r in env2.rows_in]
    assert {i["reason"] for i in env2.call()["incomplete"]} == {"in_session_unstable"}


def test_a_head_missing_a_lane_is_incomplete(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run()
    env.rows_act += frows("actions", HEAD, "run-9", "BLOCK", [("contradiction", "dec:203", "BLOCK")])
    assert {i["reason"] for i in env.call()["incomplete"]} == {"in_session_failure"}
    env2 = Env(tmp_path / "v" if (tmp_path / "v").mkdir() is None else tmp_path)
    env2.run()
    env2.rows_in += frows("in_session", HEAD, "r", "BLOCK", [("contradiction", "dec:203", "BLOCK")])
    env2.gaps = [{"head_sha": HEAD, "route": "decision_scout", "reason": "x"}]
    assert {i["reason"] for i in env2.call()["incomplete"]} == {"actions_missing", "actions_gap"}


def test_the_last_run_row_per_seed_is_scored(tmp_path: Path) -> None:
    env = Env(tmp_path, ("a1", "a2"))
    old = "2" * 40
    env.run(head=old)
    env.run(head=HEAD)
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "NOTE")], head=old)
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    env.run(sid="a1", head="3" * 40, text="slug: changed\n")
    result = env.call()
    assert result["not_run"] == ["a2"]
    assert [h["head"] for h in result["heads"]] == ["3" * 40]
    assert result["replaced"] == []
    assert {r["head"] for r in result["replaced_complete"]} == {old, HEAD}
    assert [b["head"] for b in result["seeded_breaks"]] == [old]


def test_a_replaced_row_with_a_missing_lane_is_listed_as_replaced(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.run(head="2" * 40)
    env.run()
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    result = env.call()
    assert result["replaced"][0]["reasons"] == ["actions_missing"]
    assert result["replaced_complete"] == [] and result["incomplete"] == []


def test_recall_is_none_without_targets_of_a_stratum() -> None:
    assert scorer._recall([])["actions"]["block"] is None


def test_main_prints_one_json_object_and_types_its_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = Env(tmp_path)
    env.run()
    lanes(env, [("contradiction", "dec:203", "BLOCK")], [("contradiction", "dec:203", "BLOCK")])
    env.sheet.write_text(yaml.safe_dump({"runs": env.runs}), encoding="utf-8")
    git = FakeGit(reg_text(digest_of(env.key)), set(env.heads))
    tree = SimpleNamespace(decision_hashes=env.hashes)
    reads = scorer.Reads(env.rows_act, [], env.rows_in, {"r": FP}, lambda rev, _p: env.heads.get(rev), lambda _h: tree)
    monkeypatch.setattr(scorer, "live_loader", lambda *_a: lambda _r: reads)
    argv = [
        "score",
        "--key",
        str(env.key),
        "--plans",
        str(env.plans),
        "--run-sheet",
        str(env.sheet),
        "--day-from",
        "2026-12-14",
        "--day-to",
        "2026-12-15",
    ]
    assert scorer.main(argv, git) == 0
    assert json.loads(capsys.readouterr().out)["digest_ok"] is True
    assert scorer.main([*argv[:-1], "not-a-day"], git) == 1
    assert "error: read_failed" in capsys.readouterr().err
    assert scorer.main(argv, FakeGit(reg_text("0" * 64), set())) == 1
    assert "error: key_digest_mismatch" in capsys.readouterr().err


def test_the_live_loader_reads_both_lanes_over_the_run_days(monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.telemetry_capture.read_route as read_route

    monkeypatch.setattr(findings_read, "verdict_app_id", lambda _root: 7)
    monkeypatch.setattr(findings_read, "read_actions", lambda _g, repo, app, a, b: ([], [{"head_sha": "x"}]))
    monkeypatch.setattr(findings_read, "read_in_session_subjects", lambda _n, _c, a, b: ([], {"r": FP}))
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: SimpleNamespace(named=profile))
    monkeypatch.setattr(read_route, "content_reader", lambda profile: profile)
    reads = scorer.live_loader(FakeGit(None, set()), "2026-12-14", "2026-12-15", "p")([])
    assert reads.gaps == [{"head_sha": "x"}] and reads.printed == {"r": FP} and callable(reads.trees)


def test_each_lane_reads_its_own_day_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import scripts.telemetry_capture.read_route as read_route

    seen: dict[str, tuple[str, str]] = {}
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda _root: 7)
    monkeypatch.setattr(findings_read, "read_actions", lambda _g, repo, app, a, b: seen.update(actions=(a, b)) or ([], []))
    monkeypatch.setattr(
        findings_read, "read_in_session_subjects", lambda _n, _c, a, b: seen.update(in_session=(a, b)) or ([], {})
    )
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: SimpleNamespace(named=profile))
    monkeypatch.setattr(read_route, "content_reader", lambda profile: profile)
    git = FakeGit(None, set())
    scorer.live_loader(git, "2026-12-20", "2026-12-22", "p", in_session_from="2026-12-14", in_session_to="2026-12-14")([])
    assert seen == {"actions": ("2026-12-20", "2026-12-22"), "in_session": ("2026-12-14", "2026-12-14")}
    scorer.live_loader(git, "2026-12-20", "2026-12-22", "p")([])
    assert seen["in_session"] == ("2026-12-20", "2026-12-22")
    env = Env(tmp_path)
    env.run()
    env.sheet.write_text(yaml.safe_dump({"runs": env.runs}), encoding="utf-8")
    base = ["score", "--key", str(env.key), "--plans", str(env.plans), "--run-sheet", str(env.sheet)]
    base += ["--day-from", "2026-12-20", "--day-to", "2026-12-22"]
    assert scorer.main([*base, "--in-session-from", "2026-12-14"], git) == 1
    assert "error: in_session_range_incomplete" in capsys.readouterr().err
    reads = scorer.Reads([], [], [], {}, lambda _r, _p: None, lambda _h: None)
    monkeypatch.setattr(scorer, "live_loader", lambda *_a, **_k: lambda _r: reads)
    full = FakeGit(reg_text(digest_of(env.key)), set(env.heads))
    assert scorer.main([*base, "--in-session-from", "2026-12-14", "--in-session-to", "2026-12-14"], full) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["actions_days"] == ["2026-12-20", "2026-12-22"] and out["in_session_days"] == ["2026-12-14", "2026-12-14"]


def test_a_target_without_a_decision_hash_is_never_stale() -> None:
    seed = {"targets": [{"target_id": "r1", "target": "roadmap:T1.1", "decision_content_hash": None}]}
    reads = scorer.Reads([], [], [], {}, lambda _r, _p: None, lambda _h: None)
    assert scorer._stale(seed, HEAD, reads) == set()


def test_the_decision_scout_row_states_the_seed_variance_rule() -> None:
    note = " ".join(str(REG_DOC["personas"]["decision_scout"]["variance_note"]).split())
    assert "Seed variance rule (rec-5808" in note
    assert "at least two" in note and "x of n" in note and "unresolved" in note
