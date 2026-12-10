"""Disposition record writer, committed records, bound and report tests (split from test_disposition.py)."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.personas.disposition import __main__ as cli
from scripts.personas.disposition import derive, gate, packets, report
from scripts.personas.dual_run import pairing, records, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review

ROOT = Path(__file__).resolve().parents[2]


REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")


CR = registration.parse_row(REG_TEXT, "code_reviewer")


H1, H2, H3 = "1" * 40, "2" * 40, "3" * 40


REG_SHA = "ab" * 32


IN_REF, ACT_REF = "toolu_" + "A1b2" * 6, "litellm:gha:12345678901/1/run/2/run"


def fnd(fid: str, severity: str = "High", file: str = "a.py", line: int | None = 10) -> Finding:
    return Finding(file, line, severity, fid)


def rev(ref: str, verdict: str, findings: list[Finding], dirty: bool = False) -> Review:
    return Review(run_ref=ref, verdict=verdict, findings=tuple(findings), parsed=True, dirty=dirty)


def head(sha: str, at: float, ins: list[Review], act: list[Review]) -> HeadFacts:
    return HeadFacts(sha=sha, committed_at=at, in_session=ins, actions=act, actions_created_at=at + 1)


def pr(number: int, heads: list[HeadFacts], state: str = "closed") -> PrFacts:
    return PrFacts(number, "claude/x", state, 500.0, 500.0, ("scripts/a.py",), heads)


def ctx(row: Any = CR) -> pairing.Context:
    return pairing.Context(row, ("claude/",), lambda _t: "enabled")


def titles(missing: set[str] | None = None) -> packets.TitleOf:
    def of(lane: str, _head: str, _ref: str, fid: str) -> str | None:
        return None if fid in (missing or set()) else f"the claim about {fid} is wrong"

    return of


def break_pr(number: int = 1, sha: str = H1) -> PrFacts:
    ins = rev("i1", "REVISE", [fnd("I1", line=10), fnd("I2", file="c.py", line=5)])
    act = rev("litellm:gha:1/1", "PROCEED", [fnd("A1", file="a.py", line=12)])
    return pr(number, [head(sha, 100.0, [ins], [act])])


def item(kind: str = "break", subject: str = "verdict", sha: str = H1, change: str = "1") -> dict[str, str]:
    return {"change_id": change, "head_sha": sha, "kind": kind, "subject": subject}


def fetch_of(prs: list[PrFacts], items: list[dict[str, str]], **kw: Any) -> dict[str, Any]:
    return packets.build_fetch(
        "code_reviewer",
        prs,
        ctx(),
        items,
        kw.get("title_of", titles()),
        kw.get("recorded", set()),
        kw.get("excludes", set()),
        REG_SHA,
    )


def statuses(fetch: dict[str, Any]) -> list[str]:
    return [i["status"] for i in fetch["items"]]


def test_masked_or_colliding_subjects_get_no_record() -> None:
    fetch = fetch_of([break_pr()], [item(subject="[redacted]"), item(subject="S"), item(subject="S")])
    assert statuses(fetch) == ["masked_subject", "name_collision", "name_collision"]
    for it in fetch["items"]:
        assert derive.decide({**it, "decisive": []}, {}, {}, [], CR).reason == it["status"]


def _stage(tmp_path: Path, gate_result: str | None = "PASS", sketch: str = "assert the guard") -> tuple[Path, Path]:
    prs = [break_pr(1, H1), break_pr(2, H2)]
    prs[1].state = "open"
    fetch = fetch_of(
        prs,
        [item(), item(change="2", sha=H2), item(change="3", sha=H3), item(subject="[redacted]"), item("break", "OLD")],
        recorded={records.record_name(H1, "OLD")},
        excludes={H3[:12]},
    )
    raw = packets.assign_tokens(fetch, "s")
    work = tmp_path / "pass"
    key = packets.write_packets(fetch, {t: f"plain {t}" for t in raw}, "s", work)
    root = tmp_path / "repo"
    (root / "docs/contracts").mkdir(parents=True)
    shutil.copy(ROOT / registration.PATH, root / registration.PATH)
    claims = {}
    for input_id, box in key["inputs"].items():
        claims = {
            cid: {
                "holds": "holds",
                "severity": "High",
                "cause": "test_gap",
                "deterministic_candidate": True,
                "check_sketch": sketch,
            }
            for cid in box["claims"]
        }
        (work / "judgements" / "code_reviewer").mkdir(parents=True, exist_ok=True)
        (work / "judgements" / "code_reviewer" / f"{input_id}.json").write_text(
            json.dumps({"input": input_id, "rubric": gate.RUBRIC, "claims": claims, "groups": []})
        )
    heads = [{"head_sha": H1, "actions_run_ref": ACT_REF, "in_session_run_ref": IN_REF}]
    (work / "readback-code_reviewer.json").write_text(
        json.dumps({"registration_sha256": REG_SHA, "prs": [{"change_id": "1", "heads": heads}], "undisposed": fetch["items"]})
    )
    if gate_result:
        doc = {"result": gate_result, "rubric": gate.RUBRIC, "demoted": [], "stats": {}, "digest": gate.digest(work)}
        (work / "gate.json").write_text(json.dumps(doc))
    return work, root


def test_records_refuse_without_a_passing_gate(tmp_path: Path) -> None:
    work, root = _stage(tmp_path, gate_result="FAIL")
    with pytest.raises(ValueError, match="gate_not_passed"):
        derive.write_records(work, "code_reviewer", root)
    assert not (root / "audits").exists()
    assert cli.main(["records", "--dir", str(work)]) == 1


def test_records_validate_against_row_vocabularies(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    names = derive.write_records(work, "code_reviewer", root, date(2026, 12, 4))
    assert names == [records.record_name(H1, "verdict")]
    doc = yaml.safe_load((root / "audits/dual-run/code_reviewer" / names[0]).read_text())
    rec = records.Record.model_validate(doc)
    assert records.in_vocabulary(rec, records.vocabularies(CR.disposition))
    assert rec.in_session_run_ref == IN_REF and rec.actions_run_ref == ACT_REF and rec.deterministic_candidate is True
    with pytest.raises(ValueError, match="record_exists"):
        derive.write_records(work, "code_reviewer", root)


def test_records_pragma_only_hash_and_ref_lines(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    (name,) = derive.write_records(work, "code_reviewer", root, date(2026, 12, 4))
    text = (root / "audits/dual-run/code_reviewer" / name).read_text()
    marked = {ln.split(":", 1)[0] for ln in text.splitlines() if ln.endswith("# pragma: allowlist secret")}
    assert marked == {"head_sha", "in_session_run_ref", "registration_sha256"}
    rec = records.Record.model_validate(yaml.safe_load(text))
    assert rec.head_sha == H1 and rec.in_session_run_ref == IN_REF and rec.actions_run_ref == ACT_REF
    assert yaml.safe_load(text)["registration_sha256"] == REG_SHA
    assert "pragma" not in "".join(
        ln for ln in text.splitlines() if ln.split(":", 1)[0] in ("subject", "check_sketch", "change_id")
    )


def test_registration_sha_comes_from_the_readback(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    (name,) = derive.write_records(work, "code_reviewer", root)
    assert yaml.safe_load((root / "audits/dual-run/code_reviewer" / name).read_text())["registration_sha256"] == REG_SHA
    other, root2 = _stage(tmp_path / "two")
    readback = json.loads((other / "readback-code_reviewer.json").read_text())
    del readback["registration_sha256"]
    (other / "readback-code_reviewer.json").write_text(json.dumps(readback))
    with pytest.raises(ValueError, match="readback_lacks_registration"):
        derive.write_records(other, "code_reviewer", root2)


def test_no_record_for_open_excluded_recorded_or_undecided_items(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    derive.write_records(work, "code_reviewer", root)
    written = sorted(p.name for p in (root / "audits/dual-run/code_reviewer").glob("*.yaml"))
    assert written == [records.record_name(H1, "verdict")]
    out = derive.coverage(work, "code_reviewer", work / "readback-code_reviewer.json", root, 1)
    assert out["counts"] == {"recorded": 1, "open": 1, "excluded": 1, "undecided masked_subject": 1, "already_recorded": 1}
    assert out["unaccounted"] == 0 and out["new_files"] == 1


def test_check_sketch_refuses_title_text(tmp_path: Path) -> None:
    work, root = _stage(tmp_path, sketch="this check repeats plain t1 plain t2 plain t3 plain t4 plain t5 plain t6")
    key = json.loads((work / "key-code_reviewer.json").read_text())
    box = next(iter(key["inputs"].values()))
    assert derive.shares_run("a b c d e f g", "x a b c d e f y") and not derive.shares_run("a b c d e", "a b c d e")
    box["claims"] = {
        cid: {**c, "raw_title": "this check repeats plain t1 plain t2 plain t3 plain t4"} for cid, c in box["claims"].items()
    }
    (work / "key-code_reviewer.json").write_text(json.dumps(key))
    (work / "gate.json").write_text(json.dumps({**json.loads((work / "gate.json").read_text()), "digest": gate.digest(work)}))
    with pytest.raises(ValueError, match="sketch_shares_title"):
        derive.write_records(work, "code_reviewer", root)


def test_committed_records_parse() -> None:
    for persona in ("plan_critic", "code_reviewer"):
        vocab = records.vocabularies(registration.parse_row(REG_TEXT, persona).disposition)
        for path in (ROOT / "audits/dual-run" / persona).glob("*.yaml"):
            rec = records.Record.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
            assert rec.persona == persona and records.in_vocabulary(rec, vocab)
            assert path.name == records.record_name(rec.head_sha, rec.subject)


def _fake_cov(monkeypatch: pytest.MonkeyPatch, persona: str, specs: list[tuple[str, str, str | None]], extra: int = 0):
    """coverage over crafted items (kind, status, undecided reason); extra pads the read-back with excluded items."""
    listed, triples = [], []
    for n, (kind, status, reason) in enumerate(specs):
        entry = {"change_id": str(n), "head_sha": f"h{n}", "subject": f"s{n}", "kind": kind}
        listed.append(entry)
        item = {**entry, "status": status, "name": f"n{n}"}
        triples.append((item, SimpleNamespace(reason=reason) if reason else None, None))
    for n in range(extra):
        entry = {"change_id": f"x{n}", "head_sha": f"x{n}", "subject": "s", "kind": "break"}
        listed.append(entry)
        triples.append(({**entry, "status": "excluded", "name": "x"}, None, None))
    monkeypatch.setattr(derive, "decisions", lambda *_a: triples)
    monkeypatch.setattr(derive, "read_json", lambda _p: {"undisposed": listed})
    monkeypatch.setattr(derive, "require_gate", lambda *_a: {})
    return lambda planned=True: derive.coverage(Path("."), persona, Path("rb.json"), Path("."), 0, planned=planned)


def test_coverage_exits_1_on_a_bound_breach(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work, root = _stage(tmp_path)
    readback = work / "readback-code_reviewer.json"
    planned = derive.coverage(work, "code_reviewer", readback, root, 0, planned=True)
    assert planned["counts"]["would-record"] == 1 and planned["breach"] == [] and planned["limit"] == 3
    monkeypatch.setattr(cli, "paths", SimpleNamespace(current=lambda: SimpleNamespace(project_root=root)))
    monkeypatch.setattr(cli, "_new_files", lambda *_a: 0)
    args = ["coverage", "--dir", str(work), "--persona", "code_reviewer", "--readback", str(readback)]
    assert cli.main([*args, "--planned"]) == 0
    (work / "gate.json").write_text(json.dumps({"result": "FAIL"}))
    assert cli.main([*args, "--planned"]) == 1 and derive.coverage(work, "code_reviewer", readback, root, 0)["breach"]
    monkeypatch.undo()


def test_report_headline_splits_in_session_blocks(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    rows = report.headline(work, "code_reviewer", root)
    assert list(rows)[0] == "break" and sum(rows["break"].values()) == 5
    assert rows["break"]["open"] == 1 and rows["break"]["actions_miss"] == 1
    assert rows["break"]["excluded"] == 1 and rows["break"]["already_recorded"] == 1
    text = report.report(work, root)
    assert "single blind judge" in text and "no human gate" in text and "## Repeat diagnostic" in text
    assert report.UNCHECKED_LABEL == "unchecked: evidence outside the repository"
    assert "bound: code_reviewer 3 items, at most 1 other than an unchecked actions_only_high" in text


def test_coverage_bounds_per_persona(monkeypatch: pytest.MonkeyPatch) -> None:
    unchecked = ("actions_only_high", "undecided", "cannot_determine")
    run = _fake_cov(monkeypatch, "code_reviewer", [unchecked] * 3, extra=4)
    assert run()["breach"] == [] and run()["limit"] == 3 and run()["other"] == 0
    run = _fake_cov(monkeypatch, "code_reviewer", [unchecked] * 4, extra=3)
    assert run()["breach"] == ["bound"]
    run = _fake_cov(monkeypatch, "code_reviewer", [unchecked, ("break", "undecided", "no_decisive_claim")], extra=5)
    assert run()["breach"] == [] and run()["other"] == 1
    run = _fake_cov(
        monkeypatch,
        "code_reviewer",
        [unchecked, ("break", "undecided", "no_decisive_claim"), ("divergent_high", "open", None)],
        extra=4,
    )
    assert run()["breach"] == ["bound"] and run()["other"] == 2
    run = _fake_cov(monkeypatch, "plan_critic", [("break", "open", None)] * 2, extra=6)
    assert run()["limit"] == 2 and run()["breach"] == []
    run = _fake_cov(monkeypatch, "plan_critic", [("break", "open", None)] * 3, extra=5)
    assert run()["breach"] == ["bound"]
    with pytest.raises(derive.NoLimit):
        derive.coverage(Path("."), "scout", Path("rb.json"), Path("."), 0, planned=True)


def test_cli_exits_2_for_a_persona_with_no_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object) -> None:
        raise derive.NoLimit("no_limit_entry")

    monkeypatch.setattr(cli, "paths", SimpleNamespace(current=lambda: SimpleNamespace(project_root=tmp_path / "repo")))
    monkeypatch.setattr(cli.d, "coverage", refuse)
    monkeypatch.setattr(cli, "_new_files", lambda *_a: 0)
    args = ["coverage", "--dir", str(tmp_path / "pass"), "--persona", "plan_critic", "--readback", "rb.json"]
    assert cli.main(args) == 2
