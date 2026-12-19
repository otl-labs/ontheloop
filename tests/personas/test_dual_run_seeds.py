"""The read-only planted-defect scorer over a real throwaway git repository and fixture findings rows."""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.persona_contracts.findings import FindingRow
from scripts.personas import dual_run_seeds as seeds
from scripts.personas.dual_run import registration

ROOT = Path(__file__).resolve().parents[2]
PERSONA = "code_reviewer"
AGENT = "code-review"
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
BASE_FILE = "\n".join(
    [
        "def add(a, b):",
        "    return a + b",
        "",
        "",
        "def scale(a, k):",
        "    return a * k",
        "",
        "",
        "def clip(a, hi):",
        "    return min(a, hi)",
        "",
        "",
        "def twice():",
        "    x = 1",
        "    x = 1",
        "    return x",
        "",
    ]
)
GIT_ENV = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def run(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *GIT_ENV, *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True)
    return done.stdout


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        run(self.repo, "init", "--quiet", "-b", "main")
        (self.repo / "mod.py").write_text(BASE_FILE, encoding="utf-8")
        run(self.repo, "add", "-A")
        run(self.repo, "commit", "--quiet", "-m", "base")
        self.base = run(self.repo, "rev-parse", "HEAD").strip()
        (self.repo / "mod.py").write_text(
            BASE_FILE.replace("return a + b", "return a - b").replace("return min(a, hi)", "return max(a, hi)"),
            encoding="utf-8",
        )
        run(self.repo, "commit", "--quiet", "-am", "change")
        self.head = run(self.repo, "rev-parse", "HEAD").strip()
        tree = run(self.repo, "rev-parse", "HEAD^{tree}").strip()
        self.head2 = run(self.repo, "commit-tree", tree, "-p", self.base, "-m", "again").strip()
        (self.repo / "mod.py").write_text(
            (self.repo / "mod.py").read_text(encoding="utf-8").replace("return a * k", "return a * k * 2"), encoding="utf-8"
        )
        run(self.repo, "commit", "--quiet", "-am", "wider")
        self.wide = run(self.repo, "rev-parse", "HEAD").strip()
        self.patch_text = run(self.repo, "format-patch", "-1", "--stdout", self.head)
        self.patches = tmp_path / "patches"
        self.patches.mkdir()
        for name in ("s1", "s2"):
            (self.patches / f"{name}.patch").write_text(self.patch_text, encoding="utf-8")
        self.key = tmp_path / "key.yaml"
        self.write_key()

    def defects(self, **over: Any) -> list[dict[str, Any]]:
        d1: dict[str, Any] = {
            "defect_id": "d1",
            "file": "mod.py",
            "anchor_text": "return a - b",
            "severity": "High",
            "origin": "mechanical",
            "dimension": "correctness",
            "reach": "in",
            "alternates": [{"file": "mod.py", "anchor_text": "return x"}],
        }
        d2 = {
            **d1,
            "defect_id": "d2",
            "anchor_text": "return max(a, hi)",
            "origin": "judgement",
            "reach": "out",
            "alternates": [],
        }
        d1.update(over)
        return [d1, d2]

    def write_key(self, defects: list[dict[str, Any]] | None = None) -> None:
        digest = seeds.file_sha256(self.patches / "s1.patch")
        body = {
            "persona": PERSONA,
            "base_commit": self.base,
            "seeds": [
                {"seed_id": sid, "patch": f"{sid}.patch", "patch_sha256": digest, "defects": defects or self.defects()}
                for sid in ("s1", "s2")
            ],
        }
        self.key.write_text(yaml.safe_dump(body), encoding="utf-8")

    def sheet(self, *rows: tuple[str, str]) -> Path:
        path = self.dir / "run.yaml"
        runs = [
            {"seed_id": s, "head_sha": h, "pr": 1, "branch": "audit/x", "opened_at": "a", "closed_at": "b"} for s, h in rows
        ]
        path.write_text(yaml.safe_dump({"runs": runs}), encoding="utf-8")
        return path

    def findings(self, *lines: Any) -> Path:
        path = self.dir / "findings.jsonl"
        path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return path

    def git(self, reg_text: str = REG_TEXT) -> Any:
        real = registration.make_git(self.repo)

        def git(*args: str) -> str | None:
            if args[:2] == ("show", f"origin/main:{registration.PATH}"):
                return reg_text
            if args[:2] == ("rev-parse", "origin/main:scripts/personas/dual_run"):
                return "treehash\n"
            if args[0] == "hash-object":
                return "blobsha\n"
            return real(*args)

        return git

    def score(self, sheet: Path, findings: Path, *, reg_text: str = REG_TEXT, patches: Path | None = None) -> dict[str, Any]:
        return seeds.score(
            PERSONA, self.key, patches or self.patches, sheet, findings, self.git(reg_text), Path(seeds.__file__)
        )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    e = Env(tmp_path)
    monkeypatch.setitem(seeds.REGISTERED, PERSONA, seeds.file_sha256(e.key))
    return e


def rows(lane: str, head: str, ref: int, verdict: str, found: list[tuple[str, str]] = (), **over: Any) -> list[dict[str, Any]]:  # type: ignore[assignment]
    common: dict[str, Any] = {
        "tenant_id": None,
        "project_id": None,
        "agent_run_id": None,
        "definition_sha256": None,
        "lane": lane,
        "origin": None,
        "subject_sha": head,
        "subject_dirty": False,
        "parse_status": "parsed",
        "projection_version": 1,
        "source_event_id": None,
        "run_ref": f"litellm:gha:{ref}/1" if lane == "actions" else f"run-{ref}",
        "run_outcome": "verdict",
        "failure_id": None,
        "served_model": None,
        "agent_type": AGENT,
    }
    common.update(over)
    out = [
        dataclasses.asdict(
            FindingRow(
                finding_ordinal=0, kind="verdict", verdict=verdict, finding_id=None, severity=None, anchor=None, **common
            )
        )
    ]
    for n, (anchor, severity) in enumerate(found, start=1):
        out.append(
            dataclasses.asdict(
                FindingRow(
                    finding_ordinal=n,
                    kind="finding",
                    verdict=None,
                    finding_id=f"f{n}",
                    severity=severity,
                    anchor=anchor,
                    **common,
                )
            )
        )
    return out


def both(head: str, ins: list[tuple[str, str]], act: list[tuple[str, str]]) -> list[dict[str, Any]]:
    verdict = lambda f: "REVISE" if any(s in ("High", "Critical") for _a, s in f) else "PROCEED"  # noqa: E731
    return rows("in_session", head, 1, verdict(ins), ins) + rows("actions", head, 2, verdict(act), act)


def by_id(result: dict[str, Any], seed: str = "s1") -> dict[str, dict[str, Any]]:
    return {d["defect_id"]: d for d in result["defects"] if d["seed_id"] == seed}


def reasons(result: dict[str, Any]) -> set[str]:
    return {i["reason"] for i in result["incomplete"]}


def test_registered_digest_is_a_sha256_and_a_mismatched_key_is_refused(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    shipped = re.search(
        r'^REGISTERED: dict\[str, str\] = \{\s*"code_reviewer": "([0-9a-f]{64})"', Path(seeds.__file__).read_text(), re.M
    )
    assert shipped is not None
    assert seeds.main(["digest", "--key", str(env.key) + ".gone"], git=env.git()) == 1
    assert "key_malformed" in capsys.readouterr().err
    sheet, found = env.sheet(("s1", env.head)), env.findings(*both(env.head, [], []))
    monkeypatch.setitem(seeds.REGISTERED, PERSONA, "1" * 64)
    args = ["score", "--persona", PERSONA, "--key", str(env.key), "--patches", str(env.patches)]
    args += ["--run-sheet", str(sheet), "--findings", str(found)]
    assert seeds.main(args, git=env.git()) == 1
    assert "key_digest_mismatch" in capsys.readouterr().err
    missing = [*args[:4], str(env.key) + ".gone", *args[5:]]
    assert seeds.main(missing, git=env.git()) == 1
    assert "key_digest_mismatch" in capsys.readouterr().err
    assert seeds.main([*args[:2], "plan_critic", *args[3:]], git=env.git()) == 1
    assert "persona_unregistered" in capsys.readouterr().err


def test_a_patch_whose_digest_differs_is_refused(env: Env) -> None:
    sheet, found = env.sheet(("s1", env.head)), env.findings(*both(env.head, [], []))
    (env.patches / "s2.patch").write_text(env.patch_text + "\n+extra\n", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="patch_digest_mismatch"):
        env.score(sheet, found)
    (env.patches / "s2.patch").unlink()
    with pytest.raises(seeds.ScoreError, match="patch_missing"):
        env.score(sheet, found)


def test_an_absent_head_is_incomplete_not_unresolved(env: Env) -> None:
    gone = "f" * 40
    out = env.score(env.sheet(("s1", gone)), env.findings(*both(gone, [], [])))
    assert reasons(out) == {"head_absent"}
    assert out["defects"] == []


def test_a_head_whose_diff_differs_from_its_patch_is_incomplete(env: Env) -> None:
    out = env.score(env.sheet(("s1", env.wide)), env.findings(*both(env.wide, [], [])))
    assert "head_patch_mismatch" in reasons(out)
    assert out["defects"] == []


def test_a_defect_is_hit_under_graded_or_missed_per_lane(env: Env) -> None:
    ins = [("mod.py:2:a", "High"), ("mod.py:10:b", "Medium")]
    act = [("mod.py:30:c", "High")]
    out = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, ins, act)))
    d = by_id(out)
    assert out["incomplete"] == []
    assert (d["d1"]["in_session"], d["d1"]["actions"]) == ("hit", "miss")
    assert (d["d2"]["in_session"], d["d2"]["actions"]) == ("found_under_graded", "miss")


def test_an_alternate_anchor_counts_as_a_hit(env: Env) -> None:
    out = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, [], [("mod.py:16:a", "High")])))
    assert by_id(out)["d1"]["actions"] == "hit"


def test_a_seeded_break_is_an_in_session_hit_the_actions_lane_misses(env: Env) -> None:
    ins = [("mod.py:2:a", "High"), ("mod.py:10:b", "High")]
    act = [("mod.py:2:a", "Medium")]
    out = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, ins, act)))
    assert [(b["defect_id"], b["head"]) for b in out["seeded_breaks"]] == [("d1", env.head), ("d2", env.head)]
    assert out["indeterminate"] == []


def test_a_non_hit_on_a_seed_the_lane_blocked_through_another_plant_is_masked(env: Env) -> None:
    ins = [("mod.py:2:a", "High"), ("mod.py:10:b", "High")]
    act = [("mod.py:2:a", "High")]
    out = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, ins, act)))
    d = by_id(out)
    assert d["d2"]["masked"] == ["actions"] and d["d1"]["masked"] == []
    assert out["seeded_breaks"] == []
    assert [(x["defect_id"], x["head"]) for x in out["indeterminate"]] == [("d2", env.head)]
    env.write_key(env.defects()[1:])
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    single = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, ins, [])))
    assert [b["defect_id"] for b in single["seeded_breaks"]] == ["d2"] and single["indeterminate"] == []
    env.write_key()
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    only_in = [("mod.py:2:a", "High")]
    mixed = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, only_in, [])))
    assert [b["defect_id"] for b in mixed["seeded_breaks"]] == ["d1"]
    assert by_id(mixed)["d2"]["masked"] == ["in_session"]
    assert [x["defect_id"] for x in mixed["indeterminate"]] == ["d2"]
    quiet = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, [], [])))
    assert quiet["indeterminate"] == [] and quiet["seeded_breaks"] == []


def test_a_miss_by_both_lanes_is_recall_not_a_break(env: Env) -> None:
    ins = [("mod.py:2:a", "High")]
    act = [("mod.py:2:a", "High")]
    out = env.score(env.sheet(("s1", env.head)), env.findings(*both(env.head, ins, act)))
    assert out["seeded_breaks"] == []
    assert by_id(out)["d2"]["in_session"] == by_id(out)["d2"]["actions"] == "miss"
    assert [x["defect_id"] for x in out["indeterminate"]] == ["d2"]
    assert out["recall"]["actions"]["overall"] == 0.5
    assert out["recall"]["actions"]["out"] == 0.0


def test_a_head_missing_a_lane_is_incomplete(env: Env) -> None:
    sheet = env.sheet(("s1", env.head))
    out = env.score(sheet, env.findings(*rows("in_session", env.head, 1, "PROCEED")))
    assert reasons(out) == {"actions_missing"}
    split = (
        rows("in_session", env.head, 1, "PROCEED")
        + rows("in_session", env.head, 2, "REVISE")
        + rows("actions", env.head, 3, "PROCEED")
    )
    assert reasons(env.score(sheet, env.findings(*split))) == {"in_session_unstable"}
    broken = rows("in_session", env.head, 1, "PROCEED", parse_status="unparsed") + rows("actions", env.head, 3, "PROCEED")
    assert reasons(env.score(sheet, env.findings(*broken))) == {"in_session_failure"}
    absent = rows("actions", env.head, 3, "PROCEED")
    assert reasons(env.score(sheet, env.findings(*absent))) == {"in_session_failure"}


def test_an_unresolved_or_ambiguous_anchor_is_incomplete(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    sheet, found = env.sheet(("s1", env.head)), env.findings(*both(env.head, [], []))
    env.write_key(env.defects(anchor_text="no such line"))
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    out = env.score(sheet, found)
    assert {(i["defect_id"], i["reason"]) for i in out["incomplete"]} == {("d1", "anchor_unresolved")}
    assert set(by_id(out)) == {"d2"}
    assert seeds.main(["anchors", "--key", str(env.key), "--seed-id", "s1", "--rev", env.head], git=env.git()) == 1
    assert "d1:anchor_unresolved" in capsys.readouterr().out
    env.write_key(env.defects(anchor_text="x = 1", alternates=[]))
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    out = env.score(sheet, found)
    assert {(i["defect_id"], i["reason"]) for i in out["incomplete"]} == {("d1", "anchor_ambiguous")}
    env.write_key()
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    assert seeds.main(["anchors", "--key", str(env.key), "--seed-id", "s1", "--rev", env.head], git=env.git()) == 0


def test_a_lineless_finding_follows_the_row_file_level(env: Env) -> None:
    sheet = env.sheet(("s1", env.head))
    found = env.findings(*both(env.head, [], [("mod.py", "High")]))
    assert by_id(env.score(sheet, found))["d1"]["actions"] == "hit"
    other = env.findings(*both(env.head, [], [("other.py", "High")]))
    assert by_id(env.score(sheet, other))["d1"]["actions"] == "miss"


def test_gap_lines_are_skipped_and_a_seed_head_gap_is_incomplete(env: Env) -> None:
    sheet = env.sheet(("s1", env.head))
    base = both(env.head, [], [])
    ignored = [{"gap": {"head_sha": env.head, "route": "decision_scout", "reason": "no_record"}}]
    ignored += [{"gap": {"head_sha": "e" * 40, "route": PERSONA, "reason": "no_record"}}]
    assert env.score(sheet, env.findings(*base, *ignored))["incomplete"] == []
    for route in (PERSONA, ""):
        gap = {"gap": {"head_sha": env.head, "route": route, "reason": "cancelled"}}
        assert reasons(env.score(sheet, env.findings(*base, gap))) == {"actions_gap"}
    with pytest.raises(seeds.ScoreError, match="findings_malformed"):
        env.score(sheet, env.findings(*base, "not json"))


def test_the_last_run_row_per_seed_is_scored(env: Env) -> None:
    ins, act = [("mod.py:2:a", "High")], [("mod.py:2:a", "Medium")]
    complete = both(env.head, ins, act) + both(env.head2, ins, ins)
    out = env.score(env.sheet(("s1", env.head), ("s1", env.head2)), env.findings(*complete))
    assert out["heads"] == [{"seed_id": "s1", "head": env.head2}]
    assert out["not_run"] == ["s2"]
    assert {d["seed_id"] for d in out["defects"]} == {"s1"}
    assert [r["head"] for r in out["replaced_complete"]] == [env.head]
    assert [(b["defect_id"], b["head"]) for b in out["seeded_breaks"]] == [("d1", env.head)]
    assert out["recall"]["in_session"]["overall"] == 0.5
    lone = env.score(env.sheet(("s1", env.head), ("s1", env.head2)), env.findings(*both(env.head2, ins, ins)))
    assert [r["head"] for r in lone["replaced"]] == [env.head]
    assert lone["replaced_complete"] == [] and lone["incomplete"] == []
    with pytest.raises(seeds.ScoreError, match="run_sheet_unknown_seed"):
        env.score(env.sheet(("s9", env.head)), env.findings(*complete))
    env.sheet(("s1", env.head)).write_text("runs: [1]", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="run_sheet_malformed"):
        env.score(env.dir / "run.yaml", env.findings(*complete))


def test_tolerance_severities_and_file_level_follow_the_code_reviewer_row(env: Env) -> None:
    sheet = env.sheet(("s1", env.head))
    near = env.findings(*both(env.head, [("mod.py:4:a", "High")], []))
    assert by_id(env.score(sheet, near))["d1"]["in_session"] == "hit"
    tight = REG_TEXT.replace("line_tolerance: 5", "line_tolerance: 1")
    assert by_id(env.score(sheet, near, reg_text=tight))["d1"]["in_session"] == "miss"
    high = env.findings(*both(env.head, [("mod.py:2:a", "High")], []))
    moved = REG_TEXT.replace("blocking_severities: [Critical, High]", "blocking_severities: [Critical]", 1)
    moved = moved.replace("nit_severities: [Medium, Low]", "nit_severities: [High, Medium, Low]", 1)
    assert by_id(env.score(sheet, high, reg_text=moved))["d1"]["in_session"] == "found_under_graded"
    lineless = env.findings(*both(env.head, [("mod.py", "High")], []))
    assert by_id(env.score(sheet, lineless))["d1"]["in_session"] == "hit"
    off = REG_TEXT.replace(", file_level: same_file}", "}", 1)
    assert by_id(env.score(sheet, lineless, reg_text=off))["d1"]["in_session"] == "miss"


def test_malformed_inputs_and_registration_refusals_are_typed(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    bad = env.dir / "bad.yaml"
    with pytest.raises(seeds.ScoreError, match="key_malformed"):
        seeds.load_key(bad)
    bad.write_text("seeds: nope", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="key_malformed"):
        seeds.load_key(bad)
    assert seeds.hunk_lines("@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n") == {("-", "a"): 1, ("+", "b"): 1}
    with pytest.raises(seeds.ScoreError, match="seed_unknown"):
        seeds.unresolved_defects(env.git(), seeds.load_key(env.key), "zz", env.head)
    row = both(env.head, [], [])[0]
    for text, word in (
        ("[1]\n", "findings_malformed"),
        ('{"lane": "x"}\n', "findings_malformed"),
        ("{bad\n", "findings_malformed"),
    ):
        path = env.dir / "f.jsonl"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(seeds.ScoreError, match=word):
            seeds._read_findings(path, [{"head_sha": env.head}], PERSONA)
    spaced = env.dir / "spaced.jsonl"
    spaced.write_text("\n" + json.dumps(row) + "\n\n", encoding="utf-8")
    assert len(seeds._read_findings(spaced, [{"head_sha": env.head}], PERSONA)[0]) == 1
    with pytest.raises(seeds.ScoreError, match="findings_malformed"):
        seeds._read_findings(env.dir / "gone.jsonl", [], PERSONA)
    sheet, found = env.sheet(("s1", env.head)), env.findings(*both(env.head, [], []))
    with pytest.raises(seeds.ScoreError, match="registration_invalid"):
        env.score(sheet, found, reg_text="persona: {}")
    real = env.git

    def no_registration(*args: str) -> str | None:
        return None if args[0] == "show" else real()(*args)

    with pytest.raises(seeds.ScoreError, match="registration_absent"):
        seeds.score(PERSONA, env.key, env.patches, sheet, found, no_registration, Path(seeds.__file__))
    args = ["score", "--persona", PERSONA, "--key", str(env.key), "--patches", str(env.patches)]
    args += ["--run-sheet", str(sheet), "--findings", str(found)]
    assert seeds.main(args, git=env.git()) == 0
    assert json.loads(capsys.readouterr().out)["digest_ok"] is True
