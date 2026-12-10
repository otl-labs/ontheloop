"""The disposition pass's evidence gate: declarative card facts evaluated at the head, no card command run (rec-5994)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.personas.disposition import derive, gate
from scripts.personas.dual_run import registration

ROOT = Path(__file__).resolve().parents[2]
PERSONA = "code_reviewer"
TEXT = "alpha beta (DDP3-01) gamma"


def _git(repo: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "PATH": "/usr/bin:/bin",
    }
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env, check=True)
    return done.stdout.strip()


def fact(fid: str, kind: str = "present", path: str = "docs/x.md", text: str | None = "alpha beta") -> dict[str, Any]:
    out: dict[str, Any] = {"id": fid, "kind": kind, "path": path}
    if text is not None:
        out["text"] = text
    return out


def stage(
    tmp_path: Path, facts: list[dict[str, Any]], mark: dict[str, Any], extra: dict[str, Any] | None = None
) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    (repo / "docs/contracts").mkdir(parents=True)
    (repo / "docs/x.md").write_text(f"{TEXT}\nline two\n", encoding="utf-8")
    shutil.copy(ROOT / registration.PATH, repo / registration.PATH)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c")
    head = _git(repo, "rev-parse", "HEAD")
    work = tmp_path / "pass"
    for folder in ("packets", "cards", "judgements"):
        (work / folder / PERSONA).mkdir(parents=True)
    packet = {
        "input": "in1",
        "plan_path": None,
        "head_sha": head,
        "claims": [{"claim_id": "C1", "anchor": "a", "claimed_severity": "High", "title": "t"}],
    }
    (work / "packets" / PERSONA / "in1.json").write_text(json.dumps(packet))
    card = {
        "claim_id": "C1",
        "anchor_quote": "alpha",
        "facts": facts,
        "gloss": "",
        "for": "",
        "against": "",
        "area": "technical",
        "impact": "local",
    }
    (work / "cards" / PERSONA / "in1.json").write_text(json.dumps({"input": "in1", "cards": [card]}))
    judged = {"input": "in1", "rubric": gate.RUBRIC, "claims": {"C1": mark}, "groups": []} | (extra or {})
    (work / "judgements" / PERSONA / "in1.json").write_text(json.dumps(judged))
    (work / f"key-{PERSONA}.json").write_text(json.dumps({"persona": PERSONA, "inputs": {}, "items": []}))
    (work / "titles.json").write_text("{}")
    return work, repo


HOLDS = {"holds": "holds", "severity": "High", "evidence_ref": "f1"}


def result(
    tmp_path: Path, facts: list[dict[str, Any]], mark: dict[str, Any], extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    work, repo = stage(tmp_path, facts, mark, extra)
    return gate.gate(work, repo)


def test_gate_requires_evidence_for_every_holds(tmp_path: Path) -> None:
    assert result(tmp_path / "ok", [fact("f1")], HOLDS)["result"] == "PASS"
    for n, bad in enumerate(
        ({"holds": "holds", "severity": "High"}, {**HOLDS, "evidence_ref": "nope"}, {**HOLDS, "severity": "odd"})
    ):
        out = result(tmp_path / f"bad{n}", [fact("f1")], bad)
        assert out["result"] == "FAIL" and out["structural"] == [f"{PERSONA}/in1"]
    assert result(tmp_path / "cannot", [], {"holds": "cannot"})["result"] == "PASS"


def test_gate_requires_a_judgement_per_input(tmp_path: Path) -> None:
    work, repo = stage(tmp_path, [fact("f1")], HOLDS)
    (work / "judgements" / PERSONA / "in1.json").unlink()
    assert gate.gate(work, repo)["result"] == "FAIL"
    work2, repo2 = stage(tmp_path / "two", [fact("f1")], HOLDS)
    doc = json.loads((work2 / "judgements" / PERSONA / "in1.json").read_text())
    doc["claims"] = {}
    (work2 / "judgements" / PERSONA / "in1.json").write_text(json.dumps(doc))
    assert gate.gate(work2, repo2)["result"] == "FAIL"
    with pytest.raises(ValueError, match="gate_not_passed"):
        gate.require_gate(work2)


def test_gate_requires_evidence_for_not_and_two_for_either(tmp_path: Path) -> None:
    facts = [fact("f1"), fact("f2", "absent", text="zzz")]
    assert result(tmp_path / "n", facts, {"holds": "not", "evidence_ref": "f2"})["result"] == "PASS"
    assert result(tmp_path / "n0", facts, {"holds": "not"})["result"] == "FAIL"
    assert result(tmp_path / "e", facts, {"holds": "either", "evidence_refs": ["f1", "f2"]})["result"] == "PASS"
    for n, refs in enumerate((["f1"], ["f1", "f1"], ["f1", "anchor_quote"])):
        assert result(tmp_path / f"e{n}", facts, {"holds": "either", "evidence_refs": refs})["result"] == "FAIL"
    assert result(tmp_path / "q", facts, {**HOLDS, "evidence_ref": "anchor_quote"})["result"] == "FAIL"


def test_gate_refuses_a_judgement_of_another_rubric(tmp_path: Path) -> None:
    assert result(tmp_path / "old", [fact("f1")], HOLDS, {"rubric": "older"})["result"] == "FAIL"
    assert result(tmp_path / "none", [fact("f1")], HOLDS, {"rubric": None})["result"] == "FAIL"


@pytest.mark.parametrize(
    "bad",
    [
        fact("f1", text="not in the file"),
        fact("f1", "absent", text="alpha beta"),
        fact("f1", "path_exists", "docs/missing.md", None),
        fact("f1", "path_absent", "docs/x.md", None),
        fact("f1", "present", "-docs/x.md"),
        fact("f1", "present", "docs/../docs/x.md"),
        fact("f1", "present", ""),
        fact("f1", "present", "docs"),
        fact("f1", "present", "docs/missing.md"),
        fact("f1", "present", text="   "),
        fact("f1", "run", text="alpha"),
        fact("f1", "present", "/etc/passwd", "root"),
        fact("f1", text="alpha beta [finding-ref] gamma"),
    ],
)
def test_gate_evaluates_card_facts_at_head_unverified(tmp_path: Path, bad: dict[str, Any]) -> None:
    work, repo = stage(tmp_path, [bad], HOLDS)
    first = gate.gate(work, repo)
    assert first["result"] == "RERUN" and first["rerun_now"] == [f"{PERSONA}/in1"] and first["demoted"] == []
    again = gate.gate(work, repo)
    assert again["result"] == "RERUN"
    card = json.loads((work / "cards" / PERSONA / "in1.json").read_text())
    card["cards"][0]["gloss"] = "rewritten"
    (work / "cards" / PERSONA / "in1.json").write_text(json.dumps(card))
    final = gate.gate(work, repo)
    assert final["result"] == "PASS" and final["demoted"] == [f"{PERSONA}/in1/C1"]
    assert final["stats"][PERSONA]["holds_blocking"]["demoted"] == 1


def test_gate_evaluates_card_facts_at_head(tmp_path: Path) -> None:
    good = [
        fact("f1", text="alpha   beta"),
        fact("f2", text="alpha beta ([finding-ref]) gamma"),
        fact("f3", "absent", text="never there"),
        fact("f4", "path_exists", text=None),
        fact("f5", "path_absent", "docs/missing.md", None),
    ]
    work, repo = stage(tmp_path, good, {"holds": "either", "evidence_refs": ["f1", "f2"]})
    head = json.loads((work / "packets" / PERSONA / "in1.json").read_text())["head_sha"]
    assert all(gate.fact_holds(repo, head, f) for f in good)
    assert not gate.fact_holds(repo, head, fact("x", text="alpha [finding-ref] beta"))
    marker = repo / "ran"
    cmd = {**fact("f9"), "command": f"touch {marker}", "kind": "present"}
    assert gate.fact_holds(repo, head, cmd) and not marker.exists()
    assert not gate.fact_holds(repo, "z" * 40, good[0]) and not gate.fact_holds(repo, "short", good[0])
    out = gate.gate(work, repo)
    assert out["result"] == "PASS" and out["stats"][PERSONA]["either"]["verified_by_kind"] == {"present": 2}


def test_gate_fails_a_missing_head_duplicate_facts_and_foreign_group(tmp_path: Path) -> None:
    work, repo = stage(tmp_path, [fact("f1"), fact("f1")], HOLDS)
    assert gate.gate(work, repo)["result"] == "FAIL"
    work2, repo2 = stage(tmp_path / "g", [fact("f1")], HOLDS, {"groups": [["C1", "C9"]]})
    assert gate.gate(work2, repo2)["result"] == "FAIL"
    work3, repo3 = stage(tmp_path / "h", [fact("f1")], HOLDS)
    packet = json.loads((work3 / "packets" / PERSONA / "in1.json").read_text())
    packet["head_sha"] = "9" * 40
    (work3 / "packets" / PERSONA / "in1.json").write_text(json.dumps(packet))
    assert gate.gate(work3, repo3)["result"] == "FAIL"


def test_gate_stops_only_when_a_failing_input_changed(tmp_path: Path) -> None:
    work, repo = stage(tmp_path, [fact("f1")], {"holds": "holds", "severity": "High"})
    assert gate.gate(work, repo)["stop"] == []
    assert gate.gate(work, repo)["stop"] == []
    doc = json.loads((work / "judgements" / PERSONA / "in1.json").read_text())
    doc["claims"]["C1"]["note"] = "re-judged"
    (work / "judgements" / PERSONA / "in1.json").write_text(json.dumps(doc))
    assert gate.gate(work, repo)["stop"] == [f"{PERSONA}/in1"]


def test_records_refuse_a_stale_gate(tmp_path: Path) -> None:
    work, repo = stage(tmp_path, [fact("f1")], HOLDS)
    assert gate.gate(work, repo)["result"] == "PASS" and gate.require_gate(work)["result"] == "PASS"
    for rel in (
        f"judgements/{PERSONA}/in1.json",
        f"cards/{PERSONA}/in1.json",
        f"packets/{PERSONA}/in1.json",
        f"key-{PERSONA}.json",
        "titles.json",
    ):
        path = work / rel
        before = path.read_text()
        path.write_text(before + " ")
        with pytest.raises(ValueError, match="gate_stale"):
            gate.require_gate(work)
        with pytest.raises(ValueError, match="gate_stale"):
            derive.write_records(work, PERSONA, repo)
        path.write_text(before)
        assert gate.require_gate(work)["result"] == "PASS"
